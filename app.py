"""一餐入口。Streamlit 每次交互会重跑页面，网络请求和写入只在提交事件中执行。"""
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st
from pydantic import ValidationError

from yican.agent import InputError, estimate
from yican.demo import demo_mode, open_guest, request_origin, reset_guest
from yican.journal import Journal
from yican.ui.history import history
from yican.ui.presentation import brand, diary, overview, styles, welcome
from yican.ui.recording import fine, ordinary
from yican.ui.review import review
from yican.ui.targets import targets

st.set_page_config(page_title="一餐 · 饮食日记", page_icon="🌱", layout="wide")
styles()
state = st.session_state
try:
    demo = demo_mode(st.get_option("server.address"))
except ValueError as exc:
    st.error(str(exc))
    st.stop()
book = None
rows = []
state.task_saver = None
if demo:
    db, expired = open_guest(state)
    if expired:
        state.notice = "上次体验已过期，已开启空白日记。"
        st.rerun()
else:
    db = Journal()
    from yican.memory import FoodBook
    from yican.checkpoints import MealSaver
    from yican.ui.resume import pending_tasks, show_trace
    from yican.ui.library import library, confirm_calibration
    try:
        book = FoodBook(db)
        rows = book.dishes()
        state.task_saver = MealSaver(db)
    except (sqlite3.Error, ValidationError):
        book = None
        st.warning("个人库或草稿库暂不可用，可继续无记忆记录。新草稿刷新后会丢失。")
now = datetime.now(ZoneInfo("Asia/Shanghai"))
today = now.date()
slots = ["早餐", "午餐", "晚餐", "加餐"]
default_slot = 0 if now.hour < 10 else 1 if now.hour < 15 else 2 if now.hour < 21 else 3
state.setdefault("serial", 0)


def request_estimate(*args, **kwargs):
    """初估和追问都从这里获得当前会话的访客身份。"""
    if demo:
        return estimate(*args, **kwargs, visitor=state.visitor, origin=request_origin(st.context))
    return estimate(*args, **kwargs)


a, b = st.columns([3, 1], vertical_alignment="center")
with a:
    brand(demo)

# 一次重跑内日期、导航和草稿分支共用同一判断，避免确认时改变原草稿日期或页面。
pending = not demo and "pending_fact" in state
has_draft = "draft" in state or pending
state.setdefault("selected_day", today)
if "move_to" in state:
    state.selected_day = state.pop("move_to")
day = b.date_input("记录日期", None, max_value=today, label_visibility="collapsed",
                   disabled=has_draft, key="selected_day")
if day is None:
    st.info("请先选择记录日期。")
    st.stop()
entries = db.entries(day)
goals, start, following = db.target_period(day)
if demo and not has_draft and state.get("view", "普通记录") == "普通记录" and not entries:
    welcome()
if demo:
    st.caption("临时日记 · 刷新可能重置，闲置两小时后再操作将清空。营养结果仅供参考，不提供医学诊断。")
if "notice" in state:
    st.success(state.pop("notice"))
view = st.segmented_control("功能", ["普通记录", "精细记录", "历史记录", "每日目标"] + (["个人食物库"] if book else []),
                            default="普通记录", required=True, width="stretch",
                            disabled=has_draft, label_visibility="collapsed", key="view")
if view != "历史记录":
    state.pop("seen_entries", None)
if view != "每日目标":
    state.pop("seen_targets", None)
left, right = st.columns([1.45, 1], gap="large")
with left, st.container(key="composer"):
    try:
        if state.task_saver and not has_draft and view in ("普通记录", "精细记录"):
            pending_tasks(state.task_saver, book)
        if pending:
            confirm_calibration(book, state.pending_fact)
        elif has_draft:
            review(state.draft, db, demo=demo, request_estimate=request_estimate, book=book)
        elif not demo and view == "个人食物库":
            library(book, today)
        elif view == "每日目标":
            targets(db, day, goals, start, following)
        elif view == "历史记录":
            history(db, day, entries, today=today, slots=slots, demo=demo)
        else:
            slot = st.radio("餐次", slots, index=default_slot, horizontal=True, key="slot")
            if view == "精细记录":
                fine(day, slot, demo=demo)
            else:
                ordinary(day, slot, demo=demo, request_estimate=request_estimate, book=book, rows=rows)
    except sqlite3.Error:
        st.error("数据库操作失败，请稍后重试。")
    except InputError as exc:
        st.error(str(exc))
    except (ValidationError, ValueError):
        st.error("请检查餐食名称、必填数字、单位和用量，未保存记录。")

with right:
    overview(day, entries, goals, today)
    diary(entries)

if demo:
    with st.expander("结束体验"):
        st.caption("清空本次会话的全部餐食、目标和草稿，操作无法撤销。")
        if st.button("清空本次体验"):
            reset_guest(state)
            state.notice = "本次体验数据已清空。"
            st.rerun()

if state.task_saver:
    show_trace(state.task_saver, state.get("draft", {}).get("id"))
