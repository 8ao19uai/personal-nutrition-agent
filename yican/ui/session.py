"""只操作当前 Streamlit 会话的临时状态，不持有数据库连接。"""
from yican import workflow

import streamlit as st


def clear_draft(message):
    """写入成功或放弃后，移除旧快照并换一组表单编号。"""
    state = st.session_state
    state.pop("draft", None)
    state.pop("sample_text", None)
    state.pop("seen_entries", None)
    state.pop("seen_targets", None)
    state.serial += 1
    state.notice = message
    st.rerun()


def preview(day, slot, **context):
    """新建草稿才分配编号，之后追问或编辑沿用同一编号。"""
    st.session_state.draft = workflow.start(day, slot, saver=st.session_state.get("task_saver"), **context)
    st.rerun()


def advance(action, draft, **kwargs):
    # 本机数据库暂不可用时新建的会话草稿，不会半途切换到持久模式。
    saver = st.session_state.get("task_saver") if "revision" in draft else None
    return workflow.advance(action, draft, saver=saver, **kwargs)
