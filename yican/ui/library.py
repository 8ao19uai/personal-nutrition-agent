"""个人食物库。表单编号包含版本，旧页面不能静默覆盖其他页面的校准。"""
import streamlit as st

from yican.agent import InputError
from yican.memory import Dish, Evidence, UNITS
from yican.discovery import history
from .discovery import propose, linked_history


def dish_title(dish):
    return " · ".join((dish.name, dish.place, dish.spec, dish.method))


def edit_dish(book, key=None, dish=None, version=None):
    with st.form(f"dish-{key}-{version}", clear_on_submit=dish is None):
        name = st.text_input("菜名", dish.name if dish else "", placeholder="鸡腿饭")
        place = st.text_input("地点与档口", dish.place if dish else "", placeholder="一食堂三号窗")
        spec = st.text_input("规格", dish.spec if dish else "", placeholder="标准份")
        method = st.text_input("做法", dish.method if dish else "", placeholder="卤制")
        aliases = st.text_input("别名（逗号分隔）", "，".join(dish.aliases) if dish else "")
        if dish:
            st.caption("修改菜名、档口、规格或做法会停用原证据。只改别名不受影响。")
        if st.form_submit_button("保存修改" if dish else "添加菜品"):
            data = Dish(name=name, place=place, spec=spec, method=method,
                        aliases=[a.strip() for a in aliases.replace("，", ",").split(",") if a.strip()])
            book.put(data, key, version)
            st.session_state.notice = "已保存菜品。请按实际凭据逐项校准。"
            st.rerun()


def show_candidate(candidate):
    st.text(dish_title(candidate.dish))
    if candidate.similarity is not None:
        st.caption(f"语义相似度 {candidate.similarity:.2f} · 只表示叫法相近，需核对同款")
    else:
        st.caption("菜名或已登记别名匹配")


def try_lookup(book, today):
    from yican.recall import Query, retrieve

    with st.expander("试查同款 · 不调用百炼"):
        st.caption("按今天有效的校准凭据试查。不会记餐或改动凭据。语义检索需要本机可选依赖与模型。")
        with st.form("test-lookup"):
            name = st.text_input("试查描述", placeholder="如 一食堂的西红柿炒鸡蛋", max_chars=300)
            use = st.checkbox("试查时加入语义候选", value=False)
            submit = st.form_submit_button("查找同款")
        if submit and name.strip():
            matches, warning = retrieve(book, Query(), name, today, None, semantic=use)
            if warning:
                st.warning(warning)
            for match in matches:
                show_candidate(match)
            if not matches:
                st.info("未找到有有效校准的同款候选。")
        if st.button("重建本机语义索引"):
            try:
                from yican.semantic import index
                index.rebuild(book)
            except Exception:
                st.warning("重建失败，请检查本机语义依赖和模型。菜名与别名查找仍可用。")
            else:
                st.success("已从个人食物库重建索引，日记和校准未改动。")


def library(book, today):
    st.subheader("个人食物库")
    st.caption("同名菜品按档口、规格与做法分开。只登记亲自称重或包装标签，不要把估算当实测。")
    rows = book.dishes()
    meals = history(book)
    propose(book, meals, rows)
    with st.expander("添加个人菜品", expanded=not rows and not meals):
        edit_dish(book)
    if not rows:
        return
    try_lookup(book, today)
    st.markdown("**已确认菜品**")
    choices = {k:(d,v) for k,d,v in rows}
    opening = st.session_state.pop("open_dish", None)
    if opening in choices:
        st.session_state.dish_key = opening
    key = st.selectbox("选择个人菜品", list(choices), key="dish_key",
                       format_func=lambda i: dish_title(choices[i][0]))
    dish, version = choices[key]
    prefix = f"{key}-{version}"
    st.text("别名 · " + ("、".join(dish.aliases) or "未填写"))
    facts = book.facts(key)
    linked_history(book, meals, key, version, facts)
    if not facts:
        st.info("尚无可用证据。添加一次校准后可供复购参考。")
    for field, unit in UNITS.items():
        values = [e.value for _, e in facts if e.field == field]
        if values:
            st.write(f"**{field}**　{len(values)} 份独立凭据 · {min(values):g}–{max(values):g} {unit}")
    with st.form("calibrate"+prefix, clear_on_submit=False):
        st.markdown("**新增独立证据**")
        field = st.selectbox("校准属性", list(UNITS), format_func=lambda f: f"{f}（{UNITS[f]}）")
        value = st.number_input("实称或标签数值", value=None, min_value=0., max_value=100000.)
        day = st.date_input("凭据日期", today, max_value=today)
        origin = st.text_input("原始凭据编号", placeholder="例如 秤单-1226-午餐，同一凭据请沿用同一编号")
        confirm = st.checkbox("已核对与旧值的差异，确认为新的独立样本")
        if st.form_submit_button("保存校准"):
            book.record(key, version, Evidence(field=field, value=value, day=day, origin=origin),
                        confirm=confirm)
            st.session_state.notice = "已校准，仅用于该属性。"
            st.rerun()
    for eid, fact in facts:
        with st.expander(f"{fact.day} · {fact.source} · {fact.field} {fact.value:g} {UNITS[fact.field]}"):
            st.text(f"凭据 {fact.origin} · 证据 {eid[:8]}")
            new = st.number_input("更正数值", value=fact.value, min_value=0., key=eid)
            sure = st.checkbox("确认变更这份原始证据", key="sure"+prefix+eid)
            a, b = st.columns(2)
            if a.button("更正证据", key="edit"+eid, disabled=not sure):
                book.record(key, version, Evidence(**(fact.model_dump() | {"value": new})),
                            replace=eid, confirm=True)
                st.rerun()
            if b.button("删除证据", key="delete"+eid, disabled=not sure):
                book.revoke(key, version, eid)
                st.rerun()
    with st.expander("管理菜品"):
        edit_dish(book, key, dish, version)
        sure = st.checkbox("删除该菜品及其证据，保留已确认的日记", key="delete"+prefix)
        if st.button("删除个人菜品", disabled=not sure):
            book.delete(key, version)
            st.rerun()


def recall_fields(rows):
    """未显式选择同款时只生成候选，不自动套用历史数字。"""
    from yican.recall import Query

    with st.expander("复购参考 · 可选同款、补充实称"):
        enabled = st.checkbox("参考个人食物库", value=True)
        semantic = st.checkbox("也查找相似说法（本机实验）", value=False)
        st.caption("需同时开启个人库参考。有文字描述时在本机找相似菜名，选中同款后才会引用。")
        st.caption("根据描述找候选。提交时仅将菜名、相关份量或标签摘要发给百炼，不附档口和凭据编号。")
        dishes = {key: dish for key, dish, _ in rows}
        selected = st.selectbox("已确认同档口、同做法、同规格", list(dishes), disabled=not dishes,
                                format_func=lambda k: dish_title(dishes[k]), index=None,
                                placeholder="自动按描述查找，也可手动选同款")
        place = st.text_input("本餐档口（也用于查找同款）", max_chars=100, placeholder="可留空")
        a, b = st.columns(2)
        rice = a.number_input("整份米饭实称（克）", min_value=0.1, value=None, max_value=100000.)
        percent = b.number_input("米饭吃了多少（%）", min_value=0.1, max_value=100., value=None)
        whole = st.checkbox("本餐整份吃完，上方可食总重为实称，可供单独校准")
        st.caption("米饭熟重和整份总重每次选一项校准。取消参考可关闭本次检索，是否整理到个人库可在保存前单独选择。")
    dish = dishes.get(selected)
    clue = dict(place=place)
    if dish:
        if place and place.strip() != dish.place:
            raise InputError("所选菜品和限定档口不同，请核对后再试。")
        clue = dish.model_dump(exclude={"aliases"})
    return Query(**clue, selected_id=selected, rice_grams=rice, rice_pct=percent, whole_weighed=whole), enabled, semantic


def choose_match(draft, book, estimate):
    from .session import advance

    st.subheader("这次是哪一份？")
    st.caption("尚未调用模型。请核对档口、规格与做法，拿不准可以跳过。")
    st.text(draft["caption"])
    for candidate in draft["options"]:
        with st.container(border=True):
            show_candidate(candidate)
            for note in candidate.summary:
                st.text(note)
            if candidate.previous is not None:
                st.text(f"本次优先用实称。历史该项为 {candidate.previous:g} 克。")
            if st.button("选这份并估算", key="use"+candidate.key):
                st.session_state.draft = advance("choose", draft, book=book, estimate=estimate,
                                                 choice=candidate.key)["draft"]
                st.rerun()
    if st.button("跳过匹配，直接估算"):
        st.session_state.draft = advance("ignore", draft, estimate=estimate)["draft"]
        st.rerun()
    if st.button("放弃草稿"):
        from .session import clear_draft
        advance("discard", draft)
        clear_draft("未新增记录。")


def suggest_calibration(draft):
    match = draft.get("match")
    if not match:
        return
    current = draft["query"].current(draft.get("weight"))
    if current:
        field, value = current
        # 不跨页面携带照片、用户对话或模型输出。
        st.session_state.pending_fact = dict(
            key=match.key, version=match.version, previous=match.previous,
            title=dish_title(match.dish), meal_id=draft["id"],
            fact=Evidence(field=field, value=value, origin="原餐 "+draft["id"][:8], day=draft["day"]))


def confirm_calibration(book, pending):
    st.subheader("本餐已保存 · 是否更新个人库？")
    st.text(pending["title"])
    fact = pending["fact"]
    st.text(f"本次实称 · {fact.field} {fact.value:g} 克")
    previous = pending["previous"]
    if previous is not None and previous != fact.value:
        st.warning(f"与历史参考 {previous:g} 克不同。确认后新增独立读数，优先参考最近一次，保留历史范围。")
    st.caption("此选择不会撤销本次日记。仅在亲自称过并确认同款时更新。")
    if st.button("仅保存本餐，不更新记忆"):
        del st.session_state.pending_fact
        st.rerun()
    if st.button("确认新增实称证据", disabled=book is None):
        book.record(pending["key"], pending["version"], fact, confirm=True, meal_id=pending["meal_id"])
        del st.session_state.pending_fact
        st.session_state.notice = "已新增一份独立称重凭据。"
        st.rerun()
