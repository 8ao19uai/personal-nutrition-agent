"""一次页面提交推进一次图。等待期间由 Streamlit 保管草稿，图本身不持有会话。"""
from dataclasses import dataclass
from datetime import date
import sqlite3
from typing import Callable, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from pydantic import BaseModel, Field, ValidationError

from yican.agent import InputError
from yican.examples import mark_example
from yican.meals.models import Meal
from yican.memory import FoodBook
from yican.recall import retrieve, save_personal, verify
from yican.agent.tools import available_tools


class Draft(BaseModel):
    id: str = Field(min_length=1)
    day: date
    slot: str = Field(min_length=1)
    meal: Meal


class State(TypedDict, total=False):
    action: str
    draft: dict
    choice: str
    other: str
    status: str
    discovery: str | None


@dataclass
class Services:
    estimate: Callable | None
    save: Callable | None
    book: FoodBook | None


def question_of(draft):
    meal = draft.get("meal")
    return meal.estimate.question if meal and meal.estimate else None


def route(state):
    action, draft = state["action"], state["draft"]
    if action == "discard":
        return "discard"
    if action == "start" and "meal" not in draft:
        return "lookup" if draft.get("query") else "infer"
    if draft.get("options") and action in ("choose", "ignore"):
        return "resolve"
    if draft.get("match") and action == "ignore":
        return "resolve"
    Draft.model_validate(draft)
    if action == "manual" and not draft["meal"].estimate:
        return "preview"
    if not draft.get("editing"):
        if question_of(draft):
            if action == "skip":
                return "skip"
            if action == "answer" and (state.get("choice") or state.get("other", "").strip()):
                return "infer"
        elif action == "confirm":
            return "write"
    raise InputError("当前草稿不支持此操作，请重新核对。")


def lookup(state: State, runtime: Runtime[Services]):
    draft = state["draft"].copy()
    query = draft["query"]
    query.current(draft.get("weight"))
    query.check_context(draft["caption"])
    draft["original_text"] = draft["caption"]
    draft["caption"] = query.caption(draft["caption"])
    if not runtime.context.book or not draft.get("allow_memory", True) or available_tools(draft["original_text"]):
        return {"draft": draft}
    try:
        candidates, draft["recall_notice"] = retrieve(
            runtime.context.book, query, draft["original_text"], draft["day"], draft.get("weight"),
            semantic=draft.get("semantic", False))
    except (sqlite3.Error, ValidationError):
        candidates = []
        draft["fallback"] = True
    if candidates:
        if (len(candidates) == 1 and candidates[0].similarity is None
                and all((query.place, query.spec, query.method, query.name))):
            draft["match"] = candidates[0]
        else:
            draft["options"] = candidates
    return {"draft": draft}


def resolve(state):
    draft = state["draft"].copy()
    options = draft.pop("options", [])
    if options:
        draft["asked"] = True
    draft.pop("match", None)
    draft["declined"] = state["action"] == "ignore"
    if state["action"] == "choose":
        found = next((m for m in options if m.key == state["choice"]), None)
        if not found:
            raise InputError("请选择当前候选菜品或跳过。")
        draft["match"] = found
    return {"draft": draft}


def infer(state: State, runtime: Runtime[Services]):
    draft = state["draft"].copy()
    args = {"weight": draft.get("weight")}
    if state["action"] == "answer":
        draft["reply"] = dict(question=question_of(draft).text, selected=state["choice"],
                              answer_text=state["other"].strip())
        draft["initial_kcal"] = draft["meal"].nutrition.kcal
        draft["asked"] = True
    args.update(draft.get("reply", {}))
    if "original_text" in draft:
        args["tool_text"] = draft["original_text"]
    match = draft.get("match")
    if match:
        if not runtime.context.book:
            raise InputError("个人库不可用，请跳过或不引用记忆。")
        with runtime.context.book.journal.connect() as db:
            verify(db, match)
        # 已知配方和标签仍走原工具路径，不能给工具添加历史数字。
        if available_tools(draft["original_text"] + " " + args.get("answer_text", "")):
            draft.pop("match")
            match = None
        elif match.refs:
            args["reference"] = "\n".join(match.summary)
    meal = runtime.context.estimate(draft["caption"], draft["photo"], **args)
    if draft.get("asked") and meal.estimate:
        meal.estimate.question = None
    if match and match.refs:
        meal.notes.extend(match.notes())
    if draft.get("fallback"):
        meal.notes.append("个人库暂不可用，本次未参考记忆。")
    draft["meal"] = mark_example(meal) if draft.get("sample") else meal
    return {"draft": draft}


def skip(state):
    draft = state["draft"].copy()
    meal = draft["meal"].model_copy(deep=True)
    meal.notes.append("已跳过追问 · " + meal.estimate.question.text)
    meal.estimate.question = None
    draft["meal"] = meal
    draft["asked"] = True
    return {"draft": draft}


def preview(state):
    Draft.model_validate(state["draft"])
    return {"status": "question" if question_of(state["draft"]) else "review"}


def write(state: State, runtime: Runtime[Services]):
    d = Draft.model_validate(state["draft"])
    discovery = None
    try:
        if runtime.context.book:
            saved, discovery = save_personal(runtime.context.book, state["draft"])
        elif state["draft"].get("match"):
            raise InputError("参考证据无法核对，请不引用记忆重新估算。")
        else:
            saved = runtime.context.save(d.id, d.day, d.slot, d.meal)
    except sqlite3.Error:
        raise InputError("日记写入失败，草稿已保留。请稍后重试。") from None
    return {"status": "saved" if saved else "duplicate", "discovery": discovery}


def build_graph():
    graph = StateGraph(State, context_schema=Services)
    graph.add_node("lookup", lookup)
    graph.add_node("clarify", lambda _: {"status": "choose"})
    graph.add_node("resolve", resolve)
    graph.add_node("infer", infer)
    graph.add_node("skip", skip)
    graph.add_node("preview", preview)
    graph.add_node("write", write)
    graph.add_node("discard", lambda _: {"status": "discarded", "draft": {}})
    graph.add_conditional_edges(START, route, ["lookup", "resolve", "infer", "skip", "preview", "write", "discard"])
    graph.add_conditional_edges("lookup", lambda s: "clarify" if s["draft"].get("options") else "infer",
                                ["clarify", "infer"])
    graph.add_edge("clarify", END)
    graph.add_edge("resolve", "infer")
    graph.add_edge("infer", "preview")
    graph.add_edge("skip", "preview")
    for last in ("preview", "write", "discard"):
        graph.add_edge(last, END)
    return graph.compile()


GRAPH = build_graph()


def advance(action, draft, *, estimate=None, save=None, book=None, choice="", other=""):
    with tracing_context(enabled=False):
        return GRAPH.invoke(dict(action=action, draft=draft, choice=choice, other=other),
                            context=Services(estimate, save, book))


def start(day, slot, *, estimate=None, book=None, **fields):
    draft = dict(id=uuid4().hex, day=day, slot=slot, **fields)
    return advance("manual" if "meal" in fields else "start", draft, estimate=estimate, book=book)["draft"]
