"""每次提交运行一次图，个人版仅在稳定的等待点保存可恢复状态。"""
from dataclasses import dataclass
from datetime import date
import sqlite3
from typing import Callable, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from pydantic import BaseModel, Field, ValidationError

from yican.trace import capture, event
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
    if draft.get("outdated"):
        raise InputError("原参考已失效，请重新核对。")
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
    event("lookup")
    draft = state["draft"].copy()
    query = draft["query"]
    query.current(draft.get("weight"))
    query.check_context(draft["caption"])
    draft["original_text"] = draft["caption"]
    draft["caption"] = query.caption(draft["caption"])
    if not runtime.context.book or not draft.get("allow_memory", True):
        event("disabled")
        return {"draft": draft}
    if available_tools(draft["original_text"]):
        event("priority")
        return {"draft": draft}
    try:
        candidates, draft["recall_notice"] = retrieve(
            runtime.context.book, query, draft["original_text"], draft["day"], draft.get("weight"),
            semantic=draft.get("semantic", False))
    except (sqlite3.Error, ValidationError):
        candidates = []
        event("fallback")
        draft["fallback"] = True
    event("candidates", count=len(candidates))
    if candidates:
        if (len(candidates) == 1 and candidates[0].similarity is None
                and all((query.place, query.spec, query.method, query.name))):
            event("exact")
            draft["match"] = candidates[0]
        else:
            draft["options"] = candidates
    return {"draft": draft}


def resolve(state):
    event("resolve")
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
    event("infer")
    draft = state["draft"].copy()
    if draft.get("photo_hash") and not draft.get("photo"):
        raise InputError("重新估算前请补传原照片。")
    args = {"weight": draft.get("weight")}
    if state["action"] == "answer":
        draft["reply"] = dict(question=question_of(draft).text, selected=state["choice"] or "",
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
            event("reference", refs=match.refs)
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
    event("preview")
    Draft.model_validate(state["draft"])
    return {"status": "question" if question_of(state["draft"]) else "review"}


def write(state: State, runtime: Runtime[Services]):
    event("write")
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
        event("storage")
        raise InputError("日记写入失败，草稿已保留。请稍后重试。") from None
    return {"status": "saved" if saved else "duplicate", "discovery": discovery}


def build_graph(saver=None):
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
    return graph.compile(checkpointer=saver)


GRAPH = build_graph()


def advance(action, draft, *, estimate=None, save=None, book=None, choice="", other="", saver=None):
    with capture(saver, draft.get("id", ""), action):
        result = _advance(action, draft, estimate, save, book, choice, other, saver)
        event("clarify" if result["status"] == "choose" else result["status"])
        return result


def _advance(action, draft, estimate, save, book, choice, other, saver):
    state = dict(action=action, draft=draft, choice=choice, other=other, status="")
    context = Services(estimate, save, book)
    with tracing_context(enabled=False):
        if saver is None:
            if "revision" in draft:
                raise InputError("请重新打开个人版恢复草稿。")
            return GRAPH.invoke(state, context=context)
        if "revision" in draft:
            saver.check(draft)
        elif action not in ("start", "manual"):
            raise InputError("缺少草稿版本，请刷新后重试。")
        if (book and book.journal.path != saver.journal.path) or (action == "confirm" and not book):
            raise InputError("个人库不可用，请稍后重试。")
        if action == "start" and not draft.get("query"):
            event("disabled")
        config = {"configurable": {"thread_id": draft["id"]}}
        result = build_graph(saver).invoke(state, config=config, context=context, durability="exit")
        if result["status"] == "discarded":
            saver.discard(draft["id"], draft["revision"])
        elif result["status"] in ("review", "question", "choose"):
            result["draft"] = dict(result["draft"], revision=draft.get("revision", 0) + 1)
        return result


def start(day, slot, *, estimate=None, book=None, saver=None, **fields):
    draft = dict(id=uuid4().hex, day=day, slot=slot, **fields)
    return advance("manual" if "meal" in fields else "start", draft, estimate=estimate,
                   book=book, saver=saver)["draft"]
