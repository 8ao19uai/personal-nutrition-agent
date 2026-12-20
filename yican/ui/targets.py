"""按生效日期编辑目标，用表单快照识别旧页面提交。"""
from datetime import timedelta
from uuid import uuid4

import streamlit as st

from yican.meals.models import LABELS, NUTRIENTS, UNITS, Nutrition
from .session import clear_draft


def targets(db, day, goals, start, following):
    state = st.session_state
    st.subheader("每日目标")
    if start:
        st.caption(f"当前采用 {start} 设置的目标。填 0 可关闭对应项目的对照。")
    else:
        st.caption("当前日期尚未设置目标。无需对照的项目可保留为 0。")
    end = f"至 {following - timedelta(days=1)}" if following else "起，沿用到下次设定"
    st.info(f"本次保存生效范围为 {day} {end}。已有饮食记录不会改变。")
    # 表单编号绑定展示时的目标版本，其他页面已修改时旧提交不能覆盖新值。
    snapshot = (day, start, following, goals.model_dump_json() if goals else None)
    previous = state.get("seen_targets")
    if previous != snapshot:
        if previous and previous[0] == day:
            st.warning("其他页面已更新目标，请检查最新数值后重新提交。")
        state.target_form_id = uuid4().hex
        state.seen_targets = snapshot
    with st.form("goal" + state.target_form_id):
        values = {}
        for k, title, unit in zip(NUTRIENTS, LABELS, UNITS):
            values[k] = st.number_input(f"{title}（{unit}）", min_value=0.0, max_value=100000.0,
                                        value=getattr(goals, k) if goals else 0.0, step=1.0)
        if st.form_submit_button("保存目标", type="primary", width="stretch"):
            db.set_targets(day, Nutrition(**values))
            clear_draft(f"每日目标已更新，生效范围为 {day} {end}。")
