"""核对草稿。追问失败保留原值，只有确认保存才写入当前日记。"""
import streamlit as st

from yican.agent import InputError
from yican.workflow import question_of
from yican.examples import mark_example
from yican.meals.models import Label
from .precise import label_form, recipe_form
from .presentation import details, model_extracted
from .session import advance, clear_draft


def _edit_precise(draft):
    # 重新换算仍使用原草稿编号。表单校验成功后才替换当前草稿。
    st.subheader("修改精细记录")
    old = draft["inputs"]
    key = "revise" + draft["id"]
    if isinstance(old, Label):
        result = label_form(key, old)
    else:
        result = recipe_form(key, old, draft["weights"])
    if result:
        meal, inputs, weights = result
        if draft.get("sample"):
            mark_example(meal)
        updated = dict(draft, meal=meal, inputs=inputs, weights=weights, editing=False)
        st.session_state.draft = advance("manual", updated)["draft"]
        st.rerun()
    if st.button("取消修改，返回草稿"):
        draft["editing"] = False
        st.rerun()


def review(draft, db, *, demo, request_estimate, book=None):
    if not demo and "revision" in draft:
        from .resume import ready
        if not ready(draft, book, request_estimate):
            return
        st.caption(f"本机草稿 · {draft['id'][:8]} · 24 小时内可继续")
    if draft.get("recall_notice"):
        st.warning(draft["recall_notice"])
    if draft.get("options"):
        from .library import choose_match
        choose_match(draft, book, request_estimate)
        return
    meal = draft["meal"]
    st.caption(f"待确认  /  {draft['day']}  ·  {draft['slot']}  ·  尚未计入统计")
    if draft.get("editing"):
        _edit_precise(draft)
        return
    if draft.get("photo") and not demo:
        st.image(draft["photo"], width=160)
    if draft.get("caption"):
        st.text(draft["caption"])
    st.text(meal.name)
    if model_extracted(meal):
        st.warning("请核对以下原始用量和单位。如与实际不符，请放弃草稿并选择精细记录。")
    if "initial_kcal" in draft:
        st.caption(f"已结合回答更新 · 初估 {draft['initial_kcal']:.1f} → 当前 {meal.nutrition.kcal:.1f} 千卡。仅保存当前结果。")
    details(meal, demo)
    if draft.get("match"):
        if st.button("不引用记忆，重新估算"):
            st.session_state.draft = advance("ignore", draft, estimate=request_estimate)["draft"]
            st.rerun()
    question = question_of(draft)
    if question:
        st.divider()
        st.markdown("**再确认一个细节**")
        st.text(question.text)
        st.caption("可点选、补充文字或两者一起用。回答会再请求一次百炼，跳过不额外计费。")
        with st.form("answer"+draft["id"]):
            # 选项可能来自模型，过滤会被控件解释为 Markdown 链接或图片的字符。
            choice = st.radio("选择一项", question.choices, index=None,
                              format_func=lambda option: option.translate(str.maketrans("[]<>", "［］＜＞")))
            other = st.text_input("补充说明（可单独填写）", max_chars=240)
            a, b = st.columns(2)
            answered = a.form_submit_button("补充并重新估算", type="primary")
            skip = b.form_submit_button("跳过，保留当前估算")
        if skip:
            st.session_state.draft = advance("skip", draft)["draft"]
            st.rerun()
        if answered and not (choice or other.strip()):
            st.error("请选择一项、补充文字，或跳过。")
        elif answered:
            try:
                with st.spinner("正在结合你的回答更新估算…"):
                    updated = advance("answer", draft, book=book, estimate=request_estimate,
                                      choice=choice, other=other)
            except InputError as exc:
                st.error(f"{exc} 原草稿仍保留，可修改回答后重试或跳过。")
            else:
                st.session_state.draft = updated["draft"]
                st.rerun()
    else:
        st.caption("请核对份量、单位和数值，保存后可以在历史记录中修改。")
        collect = False
        same_as = None
        if book and not demo:
            collect = st.checkbox("保存后自动整理到个人食物库", value=True, key="collect"+draft["id"])
            st.caption("自动归集餐次。实称与标签另行确认，估算不会成为校准凭据。")
            if collect and not draft.get("asked"):
                from .discovery import previous_meal
                same_as = previous_meal(book, draft)
        if st.button("确认保存", type="primary", width="stretch", key="save"+draft["id"]):
            result = advance("confirm", dict(draft, collect=collect, same_as=same_as), save=db.save, book=book)
            if result["status"] == "duplicate":
                clear_draft("该餐已经保存。")
            if collect and draft.get("match"):
                from .library import suggest_calibration
                suggest_calibration(draft)
            message = {"candidate": "已保存，个人食物库有新候选可核对。",
                       "linked": "已保存，已关联个人菜品。"}
            clear_draft(message.get(result["discovery"], "已保存，摄入统计已更新。"))
    if "inputs" in draft and st.button("返回修改用量", width="stretch"):
        draft["editing"] = True
        st.rerun()
    if st.button("放弃草稿", width="stretch"):
        advance("discard", draft)
        clear_draft("已放弃草稿，没有新增记录。")
