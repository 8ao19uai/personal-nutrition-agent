"""只向模型发送本次用得到的数值。匹配和证据标识始终留在本机。"""
from collections import Counter
from datetime import date
import re
from typing import Annotated
from pydantic import Field

from yican.agent import InputError
from yican.trace import event
from yican.discovery import PLACE, context_from, track
from yican.memory import Dish, Evidence, UNITS, norm
from yican.meals.models import Checked, Positive

MIN_SCORE = 0.76
SEMANTIC_LIMIT = 3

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
    similarity: float | None = None

    def notes(self):
        d = self.dish
        reason = "已核对语义候选 · " if self.similarity is not None else ""
        return [f"{reason}参考个人库 · {d.name} · {d.place} · {d.spec} · {d.method}（历史参考，非本次实测）",
                *self.summary]


def search_text(caption):
    """去掉已识别的地点与份型，保留菜名和做法。含歧义时不猜测档口。"""
    text = norm(caption)
    context = context_from(text)
    if not context or len(set(re.findall(PLACE, text))) > 1:
        return ""
    for field in ("place", "spec"):
        if context[field]:
            text = text.replace(context[field], "")
    return re.sub(r"^(?:今天|早上|中午|晚上|我|吃了?|点了?|在|的|一份|又|[，,。 ])+", "", text)


def retrieve(book, query, caption, day, weight, *, semantic=False):
    """向量只补充候选。即使向量查询失败，也照常执行 SQLite 查询。"""
    scores = None
    notice = ""
    if semantic and not query.selected_id:
        text = search_text(query.name or caption)
        if text:
            try:
                from yican.semantic import index
                scores = index.search(book, text)
                event("semantic")
            except Exception:
                # 可选依赖、模型或本地服务异常。避免把路径和底层异常发到页面。
                event("semantic_fallback")
                notice = "语义检索暂不可用，已改用菜名和别名查找。可在个人食物库重建索引。"
    return find(book, query, caption, day, weight, scores=scores), notice


def _rank(match):
    # 仅在相似度相近时优先考虑同一属性的独立样本与时效。
    facts = list(match.refs.values())
    count = max(Counter(f.field for f in facts).values(), default=0)
    newest = max((f.day for f in facts), default=date.min)
    return round(match.similarity, 2), count, newest, match.similarity


def find(book, query: Query, caption, day: date, weight, *, scores=None):
    """缺少身份字段时由用户消歧。明确冲突的结构化条件直接排除。"""
    current = query.current(weight)
    rows = book.dishes()
    text = norm(caption)
    results, extra = [], []
    context = context_from(caption)
    for key, dish, version in rows:
        if query.selected_id and key != query.selected_id:
            continue
        names = [norm(n) for n in [dish.name, *dish.aliases]]
        # 已登记的短别名可能只是另一道菜的部分名称，例如“番茄鸡蛋汤”。
        # 限制在菜名紧接汤或羹的情况，避免误伤“炒蛋配一碗汤”。
        if (not query.selected_id and not dish.name.endswith(("汤", "羹"))
                and any(n + end in text for n in names for end in ("汤", "羹"))
                and not any(n.endswith(("汤", "羹")) and n in text for n in names)):
            continue
        exact = norm(query.name) in names if query.name else any(n in text for n in names)
        similarity = None
        if not exact:
            # 每次都回查当前菜品版本。旧索引、异库条目或已删除菜品无法通过这里。
            similarity = (scores or {}).get((key, version))
            if query.selected_id or similarity is None or not MIN_SCORE <= similarity <= 1.001:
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
            match.similarity = similarity
            (results if exact else extra).append(match)
    # 先按上下文排除冲突，保留所有精确命中，最多补充三个相似菜。
    return results + sorted(extra, key=_rank, reverse=True)[:SEMANTIC_LIMIT]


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
        if "revision" in draft:
            from yican.checkpoints import consume
            consume(db, draft)
        match = draft.get("match")
        if match:
            verify(db, match)
        book.journal.insert(db, draft["id"], draft["day"], draft["slot"], draft["meal"])
        if match:
            db.executemany("INSERT INTO meal_refs VALUES(?,?)", [(draft["id"], i) for i in match.refs])
        return True, track(db, draft)
