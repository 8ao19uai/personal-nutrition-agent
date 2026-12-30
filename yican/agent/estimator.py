"""一次估算最多一次模型调用，访客和个人分开取密钥。"""
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain_core.messages import ToolMessage
from langchain_openai import ChatOpenAI
from langsmith import tracing_context
from pydantic import ValidationError

from yican import quota
from yican.trace import event, recorded
from yican.config import BASE_URL, MODEL, read_config
from .errors import InputError
from .parsing import parse_result
from .prompts import SYSTEM, build_content
from .tools import available_tools


def _chat(key, url):
    return ChatOpenAI(model=MODEL, api_key=key, base_url=url, max_retries=0, timeout=45,
                      temperature=0, max_completion_tokens=1300, use_responses_api=False,
                      extra_body={"enable_thinking": False, "parallel_tool_calls": False})


def estimate(caption, photo=None, *, weight=None, question="", selected="", answer_text="", model=None,
             visitor=None, origin=None, reference="", tool_text=None):
    if not (caption.strip() or photo):
        raise InputError("请上传照片或写下这餐吃了什么。")
    if visitor is not None:
        try:
            with quota.model_access(visitor, origin) as key, tracing_context(enabled=False):
                return _infer(caption, photo, weight, question, selected, answer_text, _chat(key, BASE_URL), "", None)
        except quota.Unavailable as exc:
            raise InputError(f"{exc} 仍可使用精细记录。") from None
        except InputError:
            raise
        except Exception:
            # 页面不显示 SDK 错误、原始响应、配置或请求信息。
            raise InputError("AI 服务暂时不可用，请稍后再试，或使用精细记录。") from None
    if model is None:
        try:
            key, url = read_config()
        except (OSError, ValueError):
            raise InputError("请检查项目根目录 .env 中的百炼北京接入地址。") from None
        if not key:
            raise InputError("未配置百炼密钥。可先使用精细记录，或在项目根目录 .env 中配置 DASHSCOPE_API_KEY。")
        model = _chat(key, url)
    return _infer(caption, photo, weight, question, selected, answer_text, model, reference, tool_text)


def _infer(caption, photo, weight, question, selected, answer_text, model, reference, tool_text):
    reply = "，".join(part for part in (selected, answer_text) if part)
    content = build_content(caption, photo, weight, question, reply)
    if reference:
        # 参考摘要不进入工具开放判断。档口和凭据编号不传给供应商。
        content[-1]["text"] += ("\n历史参考，非本次称重。仅用于直接估算，不能作为调用工具的参数。"
                                "本次描述、回答、实称优先，比例不能重复折算。\n" + reference)
    tools = []
    try:
        # 两个工具均为只读，return_direct 让结果原样返回，无需模型重写数值。
        # 追问中举例的克数来自模型，不能充当用户提供的配方或标签证据。
        tools = available_tools((caption if tool_text is None else tool_text) + " " + answer_text)
        event(tools[0].name if tools else "none")
        agent = create_agent(model, tools=tools, system_prompt=SYSTEM,
                             middleware=[ModelCallLimitMiddleware(run_limit=1, exit_behavior="error")])
        messages = agent.invoke({"messages": [{"role": "user", "content": content}]},
                                config={"recursion_limit": 5})["messages"]
    except Exception as exc:
        code = getattr(exc, "status_code", None)
        if code in (401, 403):
            event("auth")
            raise InputError("AI 服务鉴权失败，请联系维护者或使用精细记录。") from None
        if isinstance(exc, (ValueError, ValidationError)):
            if not recorded("calculate"):
                event("arguments" if tools and isinstance(exc, ValidationError) else "service")
            raise InputError("工具参数有缺项或不匹配，请核对数据，或改用精细记录。") from None
        if not recorded("calculation_error"):
            event("service")
        raise InputError("估算服务未完成请求，未保存。请稍后重试或使用精细记录。") from None

    answer = messages[-1]
    if isinstance(answer, ToolMessage):
        if answer.status == "error" and not recorded("calculate"):
            event("arguments" if answer.name in {t.name for t in tools} else "service")
    else:
        if tools:
            event("declined")
        event("direct")
    try:
        return parse_result(messages, has_photo=bool(photo), weight=weight, question=question, reply=reply)
    except InputError:
        if not isinstance(answer, ToolMessage) or answer.status == "success":
            event("result_error")
        raise
