"""历史记录的日期导航、编辑和删除。使用入口传入的当前日记和记录版本。"""
import re

import streamlit as st

from yican.agent import InputError
from yican.meals.models import LABELS, NUTRIENTS, UNITS, Nutrition
from .presentation import details, example_prefix
from .session import clear_draft


def _record_fields(prefix, meal):
    """编辑时未改动的值保持数据库原精度。"""
    result = {}
    for i, col in enumerate(st.columns(2) + st.columns(2)):
        k = NUTRIENTS[i]
        default = getattr(meal.nutrition, k)
        result[k] = col.number_input(f"{LABELS[i]}（{UNITS[i]}）", min_value=0.0, value=default,
                                     max_value=1000000.0, step=1.0, key=prefix+k)
    return result


def history(db, day, entries, *, today, slots, demo):
    state = st.session_state
    st.subheader("历史记录")
    st.caption("用顶部日期查询任一天，或跳到邻近有记录的日期。请先保存修改再切换。")
    previous, following = db.adjacent_days(day)
    if previous or following:
        for col, target, title in zip(st.columns(2), (previous, following), ("上一记录日", "下一记录日")):
            if target and col.button(f"{title} · {target}", width="stretch"):
                state.move_to = target
                st.rerun()
    versions = {key: version for key, _, _, version in entries}
    prior = state.get("seen_entries")
    if prior and prior[0] == day and prior[1] != versions:
        st.warning("其他页面已更新记录。已加载最新内容，请重新核对后再修改。")
    state.seen_entries = (day, versions)
    if not entries:
        st.info("这一天还没有记录。")
    for key, slot, meal, version in entries:
        prefix = key + "-" + str(version)
        # 折叠标题支持 Markdown，避免将用户或模型的名称渲染为外部图片。
        title = re.sub(r"[^\w\u4e00-\u9fff ·、，]", " ", meal.name)[:50]
        with st.expander(f"{example_prefix(meal)}{slot} · {title} · {meal.nutrition.kcal:.1f} 千卡"):
            details(meal, demo)
            with st.form(prefix):
                name = st.text_input("餐食名称", meal.name, max_chars=300)
                a, b = st.columns(2)
                new_slot = a.selectbox("餐次", slots, index=slots.index(slot))
                new_day = b.date_input("用餐日期", day, max_value=today)
                values = _record_fields(prefix, meal)
                update = st.form_submit_button("保存修改", type="primary")
            if update:
                if new_day is None:
                    raise InputError("请选择用餐日期。")
                updated = meal.edited(name, Nutrition(**values))
                ok = db.update(key, version, new_day, new_slot, updated)
                if ok:
                    if new_day != day:
                        state.move_to = new_day
                    clear_draft(f"已更新 {new_day} 的记录。")
                st.rerun()
            confirm = st.checkbox("确认删除这条记录", key="check"+prefix)
            if st.button("删除", key="delete"+prefix, disabled=not confirm):
                ok = db.delete(key, version)
                if ok:
                    clear_draft("已删除，统计已更新。")
                st.rerun()
