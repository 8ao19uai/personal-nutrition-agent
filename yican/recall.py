"""只向模型发送本次用得到的数值。匹配和证据标识始终留在本机。"""
from datetime import date
from typing import Annotated
from pydantic import Field

from yican.agent import InputError
from yican.discovery import context_from, track
from yican.memory import Dish, Evidence, UNITS, norm
from yican.meals.models import Checked, Positive

Clue = Annotated[str, Field(max_length=300)]


class Query(Checked):
    selected_id: Clue | None = None
    name: Clue = ""
    place: Clue = ""
    spec: Clue = ""
    method: Clue = ""
    rice_grams: Positive | None = None
    rice_pct: Annotated[Positive, Field(le=100)] | None = None
    whole_weighed: bool = False

    def check_context(self, caption):
        """描述与手选条件冲突时先核对，不能让工具分支绕过检查。"""
        for field, value in context_from(caption).items():
            selected = getattr(self, field)
            if value and selected and norm(value) != norm(selected):
                raise InputError("本餐描述与所填档口、规格或做法不一致，请核对后再估算。")

    def current(self, total):
        if self.whole_weighed:
            if total is None or self.rice_grams is not None:
                raise InputError("登记整份请填写可食总重，米饭熟重请另行校准。")
            return "整份可食重", total
        if self.rice_grams is not None:
            return "米饭熟重", self.rice_grams
        return None

    def caption(self, text):
        parts = [text]
        if self.name and norm(self.name) not in norm(text):
            parts.append(self.name)
        if self.rice_grams is not None:
            parts.append(f"本餐整份米饭熟重实称 {self.rice_grams:g} 克。")
        if self.rice_pct is not None:
            parts.append(f"米饭吃了 {self.rice_pct:g}%，该比例仅用于米饭。")
        return " ".join(filter(None, parts))


class Match(Checked):
    key: str
    version: int
    dish: Dish
    refs: dict[str, Evidence]
    summary: list[str]
    previous: float | None = None

    def notes(self):
        d = self.dish
        return [f"参考个人库 · {d.name} · {d.place} · {d.spec} · {d.method}（历史参考，非本次实测）",
                *self.summary]


def find(book, query: Query, caption, day: date, weight):
    """缺少身份字段时由用户消歧。明确冲突的结构化条件直接排除。"""
    current = query.current(weight)
    rows = book.dishes()
    text = norm(caption)
    results = []
    context = context_from(caption)
    for key, dish, version in rows:
        if query.selected_id and key != query.selected_id:
            continue
        names = [norm(n) for n in [dish.name, *dish.aliases]]
        if query.name:
            if norm(query.name) not in names:
                continue
        elif not any(n in text for n in names):
            continue
        if any(norm(getattr(query, k)) != norm(getattr(dish, k))
               for k in ("place", "method", "spec") if getattr(query, k)):
            continue
        if any(value and norm(value) != norm(getattr(dish, k)) for k, value in context.items()):
            if query.selected_id:
                raise InputError("本餐描述与所选同款的档口、规格或做法不一致，请核对。")
            continue
        facts = book.facts(key, day)
        groups = {}
        for eid, fact in facts:
            groups.setdefault(fact.field, []).append((eid, fact))
        match = Match(key=key, version=version, dish=dish, refs={}, summary=[])
        for field, pairs in groups.items():
            # 同一天优先最近登记的一份。保留全部有效独立读数的范围。
            pairs.sort(key=lambda p: p[1].day, reverse=True)
            latest = pairs[0][1]
            if current and current[0] == field:
                match.previous = latest.value
                continue
            if weight is not None and field == "整份可食重":
                continue
            values = [e.value for _, e in pairs]
            unit = UNITS[field]
            note = (f"{field}参考 {latest.value:g} {unit}（{latest.day} {latest.source}，"
                    f"{len(values)} 份凭据，范围 {min(values):g}–{max(values):g} {unit}）")
            if field == "米饭熟重" and query.rice_pct is not None:
                note += f"，按本次比例估计吃下米饭 {latest.value * query.rice_pct / 100:g} 克，只折算米饭"
            match.summary.append(note)
            match.refs.update(pairs)
        if match.refs or current or query.selected_id:
            results.append(match)
    return results


def verify(db, match):
    row = db.execute("SELECT version FROM dishes WHERE id=?", (match.key,)).fetchone()
    if row != (match.version,):
        raise InputError("参考菜品已变动，请不引用记忆重新估算，或放弃后重试。")
    for eid in match.refs:
        if not db.execute("SELECT 1 FROM evidence WHERE id=? AND dish=? AND active=1",
                          (eid, match.key)).fetchone():
            raise InputError("参考证据已失效，请不引用记忆重新估算。")


def save_personal(book, draft):
    """先锁定写事务，再复核同款。记餐、引用和候选线索一起提交或撤销。"""
    with book.journal.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM meals WHERE id=?", (draft["id"],)).fetchone():
            return False, None
        match = draft.get("match")
        if match:
            verify(db, match)
        book.journal.insert(db, draft["id"], draft["day"], draft["slot"], draft["meal"])
        if match:
            db.executemany("INSERT INTO meal_refs VALUES(?,?)", [(draft["id"], i) for i in match.refs])
        return True, track(db, draft)
