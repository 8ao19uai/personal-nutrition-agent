"""页面样式和营养概览。所有来自模型或用户的文本都需转义。"""
from base64 import b64encode
from html import escape
from pathlib import Path

import streamlit as st

from yican.examples import SAMPLE_NOTE
from yican.meals.calculations import totals
from yican.meals.models import LABELS, UNITS, NUTRIENTS


def styles():
    st.html(Path(__file__).with_name("style.css"))


def brand(demo=False):
    badge = '<em>访客演示</em>' if demo else ""
    st.html(f'<div class="brand"><i aria-hidden="true"></i>一餐<span>饮食日记</span>{badge}</div>')


def overview(day, entries, goals, today):
    values = totals([entry[2] for entry in entries])
    limits = goals.model_dump() if goals else {}
    title = "今日摄入" if day == today else day.strftime("%m 月 %d 日") + "摄入"
    goal = limits.get("kcal")
    kcal = values["kcal"]
    goal_text = f"{goal:,.2f}".rstrip("0").rstrip(".") if goal else ""
    target = f" / {goal_text} 千卡" if goal else " 千卡"
    if goal:
        percent = kcal / goal * 100
        subtitle = f"已达目标的 {percent:.0f}%"
        bar = f'<div class="track"><i style="width:{min(percent,100)}%"></i></div>'
    else:
        subtitle, bar = "可在「每日目标」设置对照值", ""
    st.html(f"""<div class="hero">
        <div class="eyebrow">{title}<span>{len(entries)} 条记录</span></div>
        <div class="energy">{kcal:,.1f}<small>{target}</small></div>
        {bar}<div class="hint">{subtitle}</div>
        </div>""")
    parts = []
    for k, title, color in zip(NUTRIENTS[1:], LABELS[1:], ("#318475", "#d78b43", "#7675aa")):
        goal = limits.get(k)
        limit = f" / {goal:g}" if goal else ""
        bar = ""
        if goal:
            bar = f'<div class="track"><i style="background:{color};width:{min(100, 100*values[k]/goal)}%"></i></div>'
        parts.append(f'<div class="macro"><b style="color:{color}">●</b> {title}'
                     f'<span><strong>{values[k]:.1f}</strong>{limit} 克</span>{bar}</div>')
    st.html('<div class="macros">' + "".join(parts) + '</div>')
    st.caption("仅汇总已保存记录的点估计，数值按未舍入结果相加。")


def details(meal, demo=False):
    if demo:
        route_note(meal)
    st.caption(meal.source)
    estimate = meal.estimate if not meal.original else None
    rows = []
    for key, title, unit in zip(NUTRIENTS, LABELS, UNITS):
        span = ""
        if estimate:
            span = f"{getattr(estimate.low,key):g} – {getattr(estimate.high,key):g} {unit}"
        value = getattr(meal.nutrition, key)
        rows.append(f"<tr><td>{title}</td><td><b>{value:,.1f}</b> {unit}</td><td>{span}</td></tr>")
    header = "估计范围" if estimate else ""
    st.html(f'<table class="nut"><thead><tr><th>营养</th><th>本次摄入</th><th>{header}</th></tr></thead>'
            + "<tbody>" + "".join(rows) + "</tbody></table>")
    if meal.original:
        st.caption("已手动修正。原值和原始依据仅供回看，原估计范围不再适用。")
        st.text("原值 · " + " / ".join(f"{name} {v:g} {unit}" for name, v, unit in
                                     zip(LABELS, meal.original.model_dump().values(), UNITS)))
    if estimate and estimate.portion_g:
        st.caption(f"可食份量约 {estimate.portion_g:g} 克，营养范围来自模型估计。")
    st.html('<ul class="notes">' + "".join(f"<li>{escape(note)}</li>" for note in meal.notes) + "</ul>")


def welcome():
    # 自绘餐盘，仅作装饰，不进入模型或营养计算。
    plate = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 282 172" aria-hidden="true">
        <g transform="rotate(-14 140 86)">
          <rect x="67" y="-46" width="144" height="264" rx="14" fill="#d4e6cb"/>
          <path d="M81 -25v230 M87 -25v230 M192 -25v230 M197 -25v230"
                stroke="#f6faf0" stroke-width="2" fill="none"/>
          <circle cx="137" cy="94" r="83" fill="#bfd6ba"/>
          <circle cx="141" cy="86" r="82" fill="#fffdf3"/>
          <circle cx="141" cy="86" r="70" fill="#f4eedc" stroke="#e6e0cb"/>
          <path d="M80 95Q67 70 90 68T111 39Q134 29 145 50T153 98Q118 111 80 95" fill="#277d57"/>
          <path d="M84 96Q78 79 99 80Q97 55 114 62Q128 52 136 72L134 110Z" fill="#95bb54"/>
          <path d="M112 91L93 62M101 74L103 62M101 74L89 73" stroke="#dfed94" stroke-width="2.4" fill="none"/>
          <path d="M123 117Q105 96 129 81Q150 58 185 84Q214 103 187 130Q152 164 123 117" fill="#fffefa"/>
          <g stroke="#e5d9b6" stroke-width="3" stroke-linecap="round">
            <path d="M153 114l4 2m17 6l-2 3m12 -23l-2 4m-11 -10l3 1m-15 31l3 2m-22 -4l-2 -3m46 -9l3 1"/>
          </g>
          <g fill="#e5673d" stroke="#fff1cb" stroke-width="2">
            <circle cx="172" cy="48" r="17"/><circle cx="188" cy="72" r="14"/>
          </g>
          <path d="M164 43q7 -6 14 1M182 68l4 -3" stroke="#ffc481" stroke-width="3" fill="none" stroke-linecap="round"/>
          <path d="M89 107Q78 91 100 86T131 95Q153 110 131 128T96 129Q83 124 89 107" fill="#fffcf0" stroke="#e7ce8a" stroke-width="1.5"/>
          <circle cx="112" cy="108" r="15" fill="#f8ad34"/><circle cx="108" cy="102" r="4" fill="#ffd469"/>
          <g fill="#f8b866" stroke="#fff2cd" stroke-width="2">
            <rect x="128" y="36" width="23" height="24" rx="5"/><rect x="136" y="59" width="25" height="23" rx="5"/>
          </g>
        </g>
        <g stroke="#896040" stroke-linecap="round" stroke-width="4">
          <path d="M256 18L219 155 M269 22L229 157"/>
        </g>
        <path fill="#33825e" d="M34 63Q6 59 13 37Q39 39 34 63M40 58Q36 36 57 37Q58 55 40 58"/>
      </svg>"""
    data = b64encode(plate.encode()).decode("ascii")
    st.html(f"""<style>.plate {{ background-image:url("data:image/svg+xml;base64,{data}"); }}</style>
    <div class="welcome">
      <div class="welcome-copy">
        <strong>这一餐，吃了多少？</strong>
        <p>拍照或写下餐食，AI 估算热量和营养。有标签或配方时，可调用工具换算。</p>
        <div class="how"><b>1</b> 选餐食 <i>→</i> <b>2</b> 核对估算 <i>→</i> <b>3</b> 保存看统计</div>
      </div>
      <div class="plate" aria-hidden="true"></div>
    </div>""")


def example_prefix(meal):
    """历史列表和当日餐单沿用已有日记中的示例备注。"""
    return "示例 · " if SAMPLE_NOTE in meal.notes else ""


def model_extracted(meal):
    """沿用旧记录的来源前缀，让核对警告和处理路径使用同一判断。"""
    return meal.source.startswith("模型提取")


def route_note(meal):
    """只描述实际结果路径。工具返回由 agent/parsing.py 校验后标记，手工换算独立显示。"""
    if model_extracted(meal):
        tool = "label_calc" if "标签" in meal.source else "recipe_calc"
        st.caption(f"AI 提取用量 → 已调用 {tool} → 程序换算")
    elif meal.estimate:
        st.caption("AI 直接估算 · 范围反映份量与做法的不确定性，未经称重验证。")
    else:
        st.caption("程序直接换算 · 没有调用 AI")


def diary(entries):
    """只显示用户已确认的餐食，未保存草稿不参与统计。"""
    with st.container(key="diary"):
        st.markdown("**当日餐单**")
        if not entries:
            st.caption("确认保存后，这里会列出每一餐。")
        for _, slot, meal, _ in entries:
            a, b = st.columns([2, 1])
            a.text(f"{example_prefix(meal)}{slot} · {meal.name}")
            b.caption(f"{meal.nutrition.kcal:,.1f} 千卡")
