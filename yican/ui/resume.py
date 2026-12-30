"""只在本机个人版显示。打开草稿不会调用营养模型、计入摄入或创建校准。"""
import streamlit as st

from yican import trace
from yican.agent import InputError, prepare_photo
from yican.checkpoints import STAGES, attach
from .session import advance, clear_draft


def pending_tasks(saver, book):
    rows = saver.pending()
    if not rows:
        st.caption("未完成的记录在本机暂存 24 小时，照片不落盘。确认保存后才计入日记。")
        return
    with st.expander(f"未完成记录 · {len(rows)} 份", expanded=True):
        st.caption("仅本机 · 从上次完成的步骤继续，未提交的输入不会保留。")
        tasks = {key: (rev, day, slot, stage) for key, rev, day, slot, stage in rows}
        labels = {key: f"{day} · {slot} · {STAGES.get(stage, '异常')} · {key[:8]}"
                  for key, _, day, slot, stage in rows}
        key = st.selectbox("选择要继续的记录", list(tasks), format_func=labels.get)
        revision = tasks[key][0]
        token = f"{key}-{revision}"
        if st.button("继续这餐", key="resume"+token, type="primary"):
            with trace.capture(saver, key, "resume"):
                draft = saver.resume(key, revision, book)
                trace.event("outdated" if draft.get("outdated") else "rechecked")
            st.session_state.draft = draft
            st.session_state.move_to = draft["day"]
            st.rerun()
        if st.checkbox("放弃这份未完成记录", key="remove"+token):
            if st.button("确认删除草稿", key="delete-task"+token):
                with trace.capture(saver, key, "discard"):
                    saver.discard(key, revision)
                    trace.event("discarded")
                clear_draft("草稿已删除，日记未改动。")


def ready(draft, book, estimate):
    saver = st.session_state.get("task_saver")
    if "revision" not in draft:
        return True
    if not saver:
        st.warning("草稿库暂不可用，请稍后刷新。")
        return False
    try:
        saver.check(draft)
    except InputError as exc:
        st.warning(str(exc))
        if st.button("退出旧草稿"):
            clear_draft("已退出旧页面，未重复记餐。")
        return False
    if draft.get("photo_hash") and not draft.get("photo"):
        st.caption("本机未保存原图。再次请求 AI 需要补传同一张照片，跳过追问或确认已有结果无需补传。")
        if draft.get("options") or draft.get("match") or draft.get("outdated") or (
                draft["meal"].estimate and draft["meal"].estimate.question):
            photo = st.file_uploader("补传原照片", type=["jpg", "jpeg", "png", "webp"],
                                     key="restore-photo"+draft["id"])
            if photo:
                try:
                    attach(draft, prepare_photo(photo.getvalue()))
                except InputError as exc:
                    st.warning(str(exc))
    if not draft.get("outdated"):
        return True
    st.warning("同款或校准已变更。旧结果已停用，可根据当餐输入重新估算，或放弃草稿。")
    caption = draft.get("original_text", draft["caption"])
    if not caption and not draft.get("photo_hash"):
        caption = st.text_input("请重新描述本餐", max_chars=1000)
    else:
        st.text(caption)
    if st.button("不引用旧记忆，重新估算"):
        query = draft.get("query")
        if query:
            query = query.model_copy(update={"selected_id": None, "name": "", "place": "",
                                             "method": "", "spec": ""})
        clean = dict(draft, caption=caption, query=query,
                     declined=True, allow_memory=False, asked=False, fallback=False)
        for field in ("outdated", "initial_kcal", "match", "options", "reply"):
            clean.pop(field, None)
        st.session_state.draft = advance("start", clean, estimate=estimate, book=book)["draft"]
        st.rerun()
    if st.button("放弃草稿"):
        advance("discard", draft)
        clear_draft("已放弃草稿，没有新增记录。")
    return False


def show_trace(saver, key):
    rows = trace.recent(saver, key)
    if not rows:
        return
    title = "当前" if key else "最近"
    with st.expander(f"本机执行追踪 · {title}任务 {rows[0][0][:8]}"):
        st.caption("每行是一次操作，括号内为从该次操作开始累计的毫秒数。只显示流程和结果，最多保留 24 小时。")
        for _, steps in rows:
            labels = []
            for step in steps:
                label = trace.LABELS[step["code"]]
                if "count" in step:
                    label += f" {step['count']}"
                if step.get("ids"):
                    label += " " + "、".join(step["ids"])
                labels.append(f"{label} ({step['ms']})")
            st.text(" → ".join(labels))
