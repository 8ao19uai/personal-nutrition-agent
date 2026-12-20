"""只操作当前 Streamlit 会话的临时状态，不持有数据库连接。"""
from uuid import uuid4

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


def preview(day, slot, meal, **context):
    """新建草稿才分配编号，之后追问或编辑沿用同一编号。"""
    st.session_state.draft = dict(id=uuid4().hex, day=day, slot=slot, meal=meal, **context)
    st.rerun()
