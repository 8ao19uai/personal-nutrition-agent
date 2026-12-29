"""收集普通或精细记录的输入，成功后交给会话生成草稿。"""
import streamlit as st

from yican.agent import prepare_photo
from yican.demo import behind_proxy
from yican.examples import PROMPTS, RICE, YOGURT, example_inputs, mark_example
from yican.quota import demo_key
from .precise import label_form, recipe_form
from .session import preview


def _local_examples(day, slot):
    st.markdown("**试一份构造示例**")
    st.caption("选一份样本查看换算依据，核对后再保存。示例不会发送给模型。")
    with st.container(horizontal=True):
        for name in (YOGURT, RICE):
            if st.button(name, key="local-" + name, width="stretch"):
                meal, inputs = example_inputs(name)
                preview(day, slot, meal=mark_example(meal), inputs=inputs, weights=None, sample=True)


def ordinary(day, slot, *, demo, request_estimate, book=None, rows=()):
    state = st.session_state
    if demo and not demo_key():
        st.subheader("先试着记一餐")
        st.caption("当前未开放 AI 估算。你可以体验标签、配方换算和完整的记录流程。")
        _local_examples(day, slot)
        st.divider()
        st.markdown("**有自己的标签或配方？**")
        st.caption("切换到「精细记录」，按实际食用量换算营养。")
        return
    st.subheader("这餐吃了什么？")
    if demo:
        st.caption("没有照片？选择构造示例填入描述，点击估算后再请求 AI。")
        with st.container(horizontal=True):
            for name in PROMPTS:
                if st.button(name, key="ai-" + name, width="stretch"):
                    state.serial += 1
                    state["caption" + str(state.serial)] = PROMPTS[name]
                    state.sample_text = PROMPTS[name]
    else:
        st.caption("上传照片或直接写下来。补充份量、做法和剩余量，有助于估算。")
    if demo:
        location = "中国香港的演示服务器" if behind_proxy() else "演示服务器"
        st.caption(f"选图即上传至{location}。提交估算或补充回答时，相关图片和文字会发送至阿里云百炼北京服务。请勿包含人脸和个人信息。照片不写入日记。")
        with st.expander("了解数据使用和 AI 额度"):
            st.caption("AI 每次估算或重新估算各占 1 次，跳过不占用。每次体验最多 6 次，每分钟 2 次，另受全站及网络来源限制。")
            st.caption("餐食和目标只在会话内存中保存，可在页面下方清空。上传缓存在会话结束后由服务端释放。"
                       "额度账本仅保留调用时间、随机会话标识和短期来源摘要。后续成功计次时清理超过 32 天的事件和超过 60 秒的摘要。"
                       "清空日记不会清除额度记录或第三方服务记录。精细记录不调用百炼。")
    photo = st.file_uploader("餐食照片", type=["jpg", "jpeg", "png", "webp"],
                             key=f"photo{state.serial}", label_visibility="collapsed")
    raw = prepare_photo(photo.getvalue()) if photo else None
    if raw and not demo:
        st.image(raw, width=200)
    with st.form(f"meal{state.serial}"):
        caption = st.text_area("用餐描述", height=90, max_chars=1000, key=f"caption{state.serial}",
                               placeholder="例如，食堂番茄炒蛋和一碗米饭，米饭吃了大半。")
        weight = st.number_input("实际吃下的可食总重（克，可选）", min_value=0.1, value=None,
                                 max_value=100000.0, placeholder="没有称重就留空")
        query, enabled, semantic = None, False, False
        if book and not demo:
            from .library import recall_fields
            query, enabled, semantic = recall_fields(rows)
        if not demo:
            st.caption("提交会将照片和本餐描述发送至百炼估算，按调用计费。本机不保存照片。")
        submit = st.form_submit_button("估算这一餐", type="primary", width="stretch")
    if submit:
        if query and not enabled:
            caption = query.caption(caption)
            query, enabled = None, False
        sample = demo and bool(state.get("sample_text")) and caption == state.sample_text
        with st.spinner("正在估算份量与营养…"):
            preview(day, slot, estimate=request_estimate, caption=caption, photo=raw,
                    weight=weight, sample=sample, query=query, book=book, allow_memory=enabled,
                    semantic=enabled and semantic)


def fine(day, slot, *, demo):
    state = st.session_state
    st.subheader("精细记录")
    if demo:
        with st.expander("用构造示例体验换算"):
            _local_examples(day, slot)
    mode = st.radio("换算依据", ["营养标签", "称重与配方"], horizontal=True)
    st.caption("精细记录不调用模型。请使用实际摄入量，未标出的数值不能当作零。")
    if mode == "营养标签":
        result = label_form(f"label{state.serial}")
    else:
        result = recipe_form(f"recipe{state.serial}")
    if result:
        meal, inputs, weights = result
        preview(day, slot, meal=meal, inputs=inputs, weights=weights)
