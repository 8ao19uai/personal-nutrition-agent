"""从确认的这一餐提取普通线索。绝不从历史摘要或模型的估算值提取校准证据。"""
from dataclasses import dataclass
from datetime import date
from uuid import uuid4
import sqlite3
import re
from unicodedata import normalize

from pydantic import TypeAdapter

from yican.agent import InputError
from yican.examples import SAMPLE_NOTE
from yican.meals.models import Checked, Label, Meal, Recipe, Text
from yican.memory import Dish, Evidence, norm

PROPOSALS = TypeAdapter(list[Evidence])


class Clues(Checked):
    name: Text
    place: str = ""
    spec: str = ""
    method: str = ""

    def group(self):
        # 缺项相同仅表示待核对的候选放在一起展示。
        return tuple(norm(value) for value in self.model_dump().values())

    def compatible(self, dish):
        return (norm(self.name) in {norm(n) for n in [dish.name, *dish.aliases]}
                and all(not value or norm(value) == norm(getattr(dish, k))
                        for k, value in self.model_dump(exclude={"name"}).items()))


@dataclass(frozen=True)
class Observation:
    meal_id: str
    version: int
    day: date
    slot: str
    meal: Meal
    clues: Clues
    dish_id: str | None
    proposals: tuple[Evidence, ...]


# 仅识别明确表达的常见食堂线索。不要把完整描述、图片或对话写进候选。
NUM = r"[一二两三四五六七八九十百零〇0-9]+"
PLACE = rf"(?:第?{NUM}食堂|[东西南北]区?食堂)(?:第?{NUM}号?(?:窗口|档口|窗))?"
SPEC = r"标准份|大份|小份|中份|普通份|大碗|小碗|中碗"
METHOD = r"卤制|清蒸|红烧|清汤|水煮|油炸|清炒|香煎|炭烤"


def single(pattern, text):
    hits = set(re.findall(pattern, text))
    return hits.pop() if len(hits) == 1 else ""


def context_from(text):
    text = normalize("NFKC", text)
    if re.search(r"不|没|换|上次|以前|另外|或者|别家", text):
        return {}
    return {"place": single(PLACE, text), "spec": single(SPEC, text), "method": single(METHOD, text)}


def clues_for(draft):
    selected = draft.get("match")
    if selected:
        return Clues(**selected.dish.model_dump(exclude={"aliases"}))
    query = draft.get("query")
    name = draft["meal"].name
    context = context_from(draft.get("original_text", draft.get("caption", "")))
    return Clues(name=name,
                 place=(query.place if query else "") or context.get("place", ""),
                 spec=(query.spec if query else "") or context.get("spec", ""),
                 method=(query.method if query else "") or context.get("method") or single(METHOD, name))


def proposals_for(draft):
    """只产生待核对的建议。已有同款的显式实称走原有的保存后确认。"""
    inputs = draft.get("inputs")
    query = draft.get("query")
    if isinstance(inputs, Label) and inputs.unit == "克":
        scale = 100 / inputs.basis
        energy = inputs.energy / 4.184 if inputs.energy_unit == "千焦" else inputs.energy
        values = {"热量": energy * scale, "蛋白质": inputs.protein_g * scale,
                  "脂肪": inputs.fat_g * scale, "碳水": inputs.carbs_g * scale}
        # 统一每 100 克的数值，避免千焦换算的浮点尾差造成假冲突。
        values = {k: round(v, 6) for k, v in values.items()}
    elif isinstance(inputs, Recipe) and draft.get("weights"):
        values = {"整份可食重": draft["weights"][0]}
    elif query and (current := query.current(draft.get("weight"))):
        values = {} if draft.get("match") else {current[0]: current[1]}
    else:
        # 只从用户本次原话提取“实称米饭 200 克”一类明确数值，不能使用模型或追问选项。
        text = draft.get("original_text", draft.get("caption", ""))
        if re.search(r"不|没|约|大概|估|上次|以前|剩|只吃|半|生重|生米|可能|左右", text):
            return []
        hits = re.findall(r"(?:米饭(?:熟重)?(?:实称|实测|称了|称重)|(?:实称|称了|称重)米饭(?:熟重)?|称了一下[，, ]*(?:这个窗口)?一份米饭)"
                          r"\s*(?:为|是|了|共|[:：])?\s*(\d+(?:\.\d+)?)\s*(?:克|g\b)", text, re.I)
        if len(hits) != 1:
            return []
        values = {"米饭熟重": float(hits[0])}
    # 不合理的建议不影响本餐保存。
    if any(not 0 <= v <= (1000 if k == "热量" else 100 if isinstance(inputs, Label) else 100000)
           for k, v in values.items()):
        return []
    return [Evidence(field=k, value=v, day=draft["day"], origin="原餐 "+draft["id"][:8])
            for k, v in values.items() if v or isinstance(inputs, Label)]


def track(db, draft):
    """调用者已经在同一事务内插入本餐。缺少足够身份时保留未关联线索。"""
    if draft.get("sample") or SAMPLE_NOTE in draft["meal"].notes or not draft.get("collect", True):
        return
    clues = clues_for(draft)
    match = draft.get("match")
    dish_id = match.key if match else None
    if not dish_id and draft.get("same_as"):
        dish_id = _attach(db, draft["same_as"], clues)
    if not dish_id and all(clues.group()) and not draft.get("declined") and draft.get("allow_memory", True):
        # 仅全字段一致且菜名也出现在用户输入时自动关联。别名交给用户确认。
        text = norm(draft.get("original_text", draft.get("caption", "")))
        if norm(clues.name) in text:
            identity = Dish(**clues.model_dump()).identity()
            row = db.execute("SELECT id FROM dishes WHERE identity=?", (identity,)).fetchone()
            dish_id = row[0] if row else None
    db.execute("INSERT INTO observations(meal_id,clues,dish_id,proposals) VALUES(?,?,?,?)",
               (draft["id"], clues.model_dump_json(), dish_id,
                PROPOSALS.dump_json(proposals_for(draft)).decode()))
    return "linked" if dish_id else "candidate"


def history(book, *, name=None, until=None):
    """按最近食用日期倒序。次数和日期由有效日记实时计算，不维护第二份计数器。"""
    with book.journal.connect() as db:
        rows = db.execute("""
            SELECT m.id,m.version,m.day,m.slot,m.data,o.clues,o.dish_id,o.proposals
            FROM observations o JOIN meals m ON m.id=o.meal_id
            WHERE (? IS NULL OR (json_extract(o.clues,'$.name')=? AND m.day<=? AND o.dish_id IS NULL))
            ORDER BY m.day DESC, m.rowid DESC""", (name, name, until.isoformat() if until else None))
        return [Observation(mid, version, date.fromisoformat(day), slot, Meal.model_validate_json(data),
                            Clues.model_validate_json(clues), dish, tuple(PROPOSALS.validate_json(proposals)))
                for mid, version, day, slot, data, clues, dish, proposals in rows]


def _check(db, row):
    """按页面快照核对原餐与关联。防止别的标签页已经改餐、忽略或采纳。"""
    current = db.execute("""SELECT m.version,o.dish_id,o.proposals FROM meals m
                            JOIN observations o ON m.id=o.meal_id WHERE m.id=?""",
                         (row.meal_id,)).fetchone()
    if (not current or current[:2] != (row.version, row.dish_id)
            or tuple(PROPOSALS.validate_json(current[2])) != row.proposals):
        raise InputError("这份记录已变更，请刷新后重新核对。")


def ignore(book, rows):
    with book.journal.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for row in rows:
            _check(db, row)
            if row.dish_id:
                raise InputError("仅可忽略尚未关联的候选。")
            db.execute("DELETE FROM observations WHERE meal_id=?", (row.meal_id,))


@dataclass(frozen=True)
class SameDish:
    dish: Dish
    existing: tuple[str, int] | None = None
    previous: Observation | None = None


def suggestions(book, draft):
    """核对草稿时提示同名旧餐。只提供本机身份选项，不读入模型上下文。"""
    if draft.get("match") or draft.get("declined") or not draft.get("allow_memory", True):
        return []
    clues = clues_for(draft)
    related = [SameDish(dish, (key, v)) for key, dish, v in book.dishes() if clues.compatible(dish)]
    seen = {r.dish.identity() for r in related}
    for row in history(book, name=clues.name, until=draft["day"]):
        data = {k: v or getattr(row.clues, k) or "未注明" for k,v in clues.model_dump().items()}
        dish = Dish(**data)
        if row.clues.compatible(dish) and dish.identity() not in seen:
            related.append(SameDish(dish, previous=row))
            seen.add(dish.identity())
    return related


def _attach(db, choice, clues):
    if not clues.compatible(choice.dish):
        raise InputError("本餐线索与所选菜品不符，请重新核对。")
    key = _target(db, choice.dish, choice.existing)
    if choice.previous:
        _associate(db, choice.previous, key, choice.dish)
    return key


def _target(db, dish, existing):
    if existing:
        key, version = existing
        stored = db.execute("SELECT data,version FROM dishes WHERE id=?", (key,)).fetchone()
        if not stored or stored[1] != version or Dish.model_validate_json(stored[0]) != dish:
            raise InputError("菜品已变更，请重新核对。")
    else:
        key = uuid4().hex
        try:
            db.execute("INSERT INTO dishes(id,identity,data) VALUES(?,?,?)",
                       (key, dish.identity(), dish.model_dump_json()))
        except sqlite3.IntegrityError:
            raise InputError("这份菜品已存在，请选择关联已有同款。") from None
    return key


def _associate(db, row, key, dish):
    _check(db, row)
    if row.dish_id or (dish and not row.clues.compatible(dish)):
        raise InputError("身份线索冲突，请分别核对菜名、档口、规格及做法。")
    db.execute("UPDATE observations SET dish_id=? WHERE meal_id=?", (key, row.meal_id))


def link(book, rows, dish: Dish, *, existing=None):
    """用户已明确核对选中餐次。新建或关联已有菜品，不因归档写入校准。"""
    if not rows:
        raise InputError("请至少选择一条用餐记录。")
    with book.journal.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        key = _target(db, dish, existing)
        for row in rows:
            _associate(db, row, key, dish if existing else None)
        return key


def unlink(book, row, version):
    """撤回一次同款判断，保留原日记，不把已采纳的读数转给其他菜品。"""
    if not row.dish_id:
        raise InputError("这餐尚未关联。")
    with book.journal.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _check(db, row)
        book._touch(db, row.dish_id, version)
        db.execute("UPDATE evidence SET active=0 WHERE dish=? AND meal_id=?",
                   (row.dish_id, row.meal_id))
        db.execute("UPDATE observations SET dish_id=NULL WHERE meal_id=?", (row.meal_id,))


def decide(book, row, version, *, accept):
    """确认或拒绝独立凭据，同一餐的待核对建议只处理一次。"""
    if not row.dish_id or not row.proposals:
        raise InputError("请先核对菜品及原始信息。")
    with book.journal.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _check(db, row)
        if accept:
            book._touch(db, row.dish_id, version)
            known = book.facts(row.dish_id, db=db)
            # 同款反复吃到同一数值的标签不算多次独立校准。
            for fact in row.proposals:
                fact.check()
                if fact.source == "包装标签" and any(
                        e.field == fact.field and round(e.value, 6) == fact.value for _, e in known):
                    continue
                book._insert(db, row.dish_id, fact, confirm=True, meal_id=row.meal_id)
        db.execute("UPDATE observations SET proposals='[]' WHERE meal_id=?", (row.meal_id,))
