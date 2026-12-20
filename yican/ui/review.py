"""核对草稿。追问失败保留原值，只有确认保存才写入当前日记。"""
import streamlit as st

from yican.agent import InputError
from yican.examples import mark_example
from yican.meals.models import Label
from .precise import label_form, recipe_form
from .presentation import details, model_extracted
from .session import clear_draft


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
        draft.update(meal=meal, inputs=inputs, weights=weights, editing=False)
        st.rerun()
    if st.button("取消修改，返回草稿"):
        draft["editing"] = False
        st.rerun()


def review(draft, db, *, demo, request_estimate):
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
    question = meal.estimate.question if meal.estimate else None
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
            meal.estimate.question = None
            meal.notes.append("已跳过追问 · " + question.text)
            st.rerun()
        if answered and not (choice or other.strip()):
            st.error("请选择一项、补充文字，或跳过。")
        elif answered:
            try:
                with st.spinner("正在结合你的回答更新估算…"):
                    updated = request_estimate(
                        draft["caption"], draft["photo"], weight=draft["weight"],
                        question=question.text, selected=choice, answer_text=other.strip(),
                    )
            except InputError as exc:
                st.error(f"{exc} 原草稿仍保留，可修改回答后重试或跳过。")
            else:
                if draft.get("sample"):
                    mark_example(updated)
                draft.update(meal=updated, initial_kcal=meal.nutrition.kcal)
                st.rerun()
    else:
        st.caption("请核对份量、单位和数值，保存后可以在历史记录中修改。")
        if st.button("确认保存", type="primary", width="stretch", key="save"+draft["id"]):
            saved = db.save(draft["id"], draft["day"], draft["slot"], meal)
            clear_draft("已保存，摄入统计已更新。" if saved else "该餐已经保存。")
    if "inputs" in draft and st.button("返回修改用量", width="stretch"):
        draft["editing"] = True
        st.rerun()
    if st.button("放弃草稿", width="stretch"):
        clear_draft("已放弃草稿，没有新增记录。")
