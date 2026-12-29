"""候选只在个人食物库核对，日常记餐无需等待处理。"""
from collections import defaultdict
from hashlib import sha256

import streamlit as st

from yican.discovery import decide, ignore, link, suggestions, unlink
from yican.memory import Dish, UNITS


def title(d):
    return " · ".join(part for part in (d.name, d.place, d.spec, d.method) if part)


def meal_title(row):
    return f"{row.day} · {row.slot} · {row.meal.nutrition.kcal:g} 千卡 · {row.meal_id[:6]}"


def propose(book, meals, dishes):
    groups = defaultdict(list)
    for row in meals:
        if not row.dish_id:
            groups[row.clues.group()].append(row)
    if not groups:
        return
    st.markdown(f"**待核对 · {len(groups)} 组**")
    st.caption("按已保存的餐食整理。相同线索放在一起，核对前不会用来估算份量。")
    index = {rows[0].meal_id: rows for rows in groups.values()}
    selected_group = st.selectbox("候选菜品", list(index), format_func=lambda i:
                                  f"{title(index[i][0].clues)}（{len(index[i])} 次）")
    group = index[selected_group]
    clues = group[0].clues
    # 关联集或日记版本变化时重置核对表单，不沿用旧的勾选。
    token = sha256(str([(r.meal_id, r.version) for r in group]).encode()).hexdigest()[:16]
    choices = {r.meal_id: r for r in group}
    with st.container(border=True):
        st.text(title(clues))
        st.caption(f"最近食用 {group[0].day} · 日记 {len(group)} 条 · 候选本身不算校准")
        if len(group) == 1:
            st.text(meal_title(group[0]))
            selected = group
        else:
            ids = st.multiselect("选择同款餐次（可分批处理）", list(choices), default=list(choices),
                                 format_func=lambda i: meal_title(choices[i]), key="meals"+token)
            selected = [choices[i] for i in ids]
        for r in selected:
            st.text(f"{r.meal_id[:6]} · {r.meal.source}")
            if r.proposals:
                st.caption("有待确认的实称或标签，关联后可单独核对。")
        related = {k:(dish,v) for k,dish,v in dishes if clues.compatible(dish)}
        target = None
        if related:
            target = st.selectbox("可能是已有同款", list(related), index=None, key="to"+token,
                                  placeholder="选择已有菜品，或在下方新建", format_func=lambda k: title(related[k][0]))
        if target:
            dish, version = related[target]
            if st.button("确认关联已有同款", type="primary", key=f"link{token}{target}{version}", disabled=not selected):
                link(book, selected, dish, existing=(target, version))
                finish("已关联所选餐次，独立证据数没有增加。", target)
        else:
            with st.form("candidate"+token):
                name = st.text_input("核对菜名", clues.name, max_chars=300)
                place = st.text_input("核对地点与档口", clues.place, placeholder="例如 一食堂三号窗口", max_chars=300)
                a,b = st.columns(2)
                spec = a.text_input("规格", clues.spec, placeholder="如 标准份", max_chars=300)
                method = b.text_input("做法", clues.method, placeholder="如 卤制", max_chars=300)
                st.caption("空白项保留为未注明。请确认选中的餐次来自同一档口、同一规格和做法。")
                if st.form_submit_button("确认建档并关联", type="primary", disabled=not selected):
                    dish = Dish(name=name, place=place.strip() or "未注明",
                                spec=spec.strip() or "未注明", method=method.strip() or "未注明")
                    key = link(book, selected, dish)
                    finish("已加入个人食物库。下方可以核对独立凭据。", key)
        if st.button("忽略所选候选，保留日记", key="ignore"+token, disabled=not selected):
            ignore(book, selected)
            finish("已忽略，原餐和统计不变。")


def finish(message, dish_id=None):
    st.session_state.notice = message
    if dish_id:
        st.session_state.open_dish = dish_id
    st.rerun()


def linked_history(book, meals, key, version, facts):
    linked = [r for r in meals if r.dish_id == key]
    if not linked:
        return
    st.caption(f"已关联 {len(linked)} 餐 · 最近食用 {linked[0].day} · 用餐次数与校准次数分开统计")
    with st.expander("查看关联日记与来源"):
        for r in linked:
            st.text(f"{meal_title(r)} · {r.meal.name} · {r.meal.source}")
        choices = {r.meal_id: r for r in linked}
        target = st.selectbox("需要纠正关联的餐次", list(choices), index=None,
                              placeholder="仅在关联有误时选择", format_func=lambda i: meal_title(choices[i]),
                              key=f"fix-{key}-{version}")
        if target:
            row = choices[target]
            st.warning("解除后该餐回到待核对，来自这餐的校准将停用。日记、统计与其他餐次保留。")
            if st.button("确认解除本餐关联", key=f"undo-{key}-{version}-{target}-{row.version}"):
                unlink(book, row, version)
                finish("已解除关联，请重新核对或忽略这条候选。", key)
    waiting = {r.meal_id:r for r in linked if r.proposals}
    if not waiting:
        return
    with st.container(border=True):
        st.markdown("**核对原始凭据**")
        chosen = st.selectbox("待核对的原餐", list(waiting), format_func=lambda i: meal_title(waiting[i]))
        row = waiting[chosen]
        for item in row.proposals:
            unit = UNITS[item.field]
            st.text(f"待确认 · {item.field} {item.value:g} {unit}")
            old = [f.value for _,f in facts if f.field == item.field]
            if old:
                st.caption(f"已有 {len(old)} 份凭据 · {min(old):g}–{max(old):g} {unit}")
                if any(round(v, 6) != item.value for v in old):
                    st.warning("数值与历史有差异。确认会新增读数，保留旧证据。")
        st.caption("仅确认亲自称量的整份或核对过的包装标签。相同的历史标签值不重复增信。")
        token = f"{key}-{version}-{chosen}-{row.version}"
        if st.button("确认作为独立凭据", key="yes"+token, type="primary"):
            decide(book, row, version, accept=True)
            finish("已核对凭据。", key)
        if st.button("不采纳，保留本餐", key="no"+token):
            decide(book, row, version, accept=False)
            finish("已略过校准，未更改原餐。", key)


def previous_meal(book, draft):
    choices = suggestions(book, draft)
    if not choices:
        return None
    options = {}
    labels = {}
    for option in choices:
        if option.previous:
            key = f"{option.previous.meal_id}-{option.previous.version}"
            label = f"与 {option.previous.day} {option.previous.slot} 一起建档"
        else:
            key = f"{option.existing[0]}-{option.existing[1]}"
            label = "关联已有菜品"
        options[key] = option
        labels[key] = f"{label} · {title(option.dish)}"
    chosen = st.selectbox("发现相似记录，确认是同款吗？", list(options), index=None,
                          format_func=labels.get, placeholder="可跳过，本次估算不受影响",
                          key="prior"+draft["id"])
    return options.get(chosen)
