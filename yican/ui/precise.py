"""本机精细记录。表单返回换算结果与可用于回填的原始输入，不接触模型和数据库。"""
import streamlit as st

from yican.foods import FOODS
from yican.meals.calculations import from_label, from_recipe
from yican.meals.models import LABELS, NUTRIENTS, Ingredient, Label, Recipe


def label_form(key, previous=None):
    def old(field):
        return getattr(previous, field, None)

    units = ["克", "毫升", "份"]
    energies = ["千焦", "千卡"]
    with st.form(key):
        name = st.text_input("商品名称", old("name") or "", max_chars=80)
        left, right = st.columns(2)
        unit = left.selectbox("标签和用量的单位", units, index=units.index(old("unit") or "克"))
        energy_unit = right.selectbox("能量单位", energies, index=energies.index(old("energy_unit") or "千焦"))
        left, right = st.columns(2)
        basis = left.number_input("标签对应数量", min_value=0.01, value=old("basis"),
                                  placeholder="每 100 克填 100，每份填 1")
        amount = right.number_input("实际吃下的数量", min_value=0.01, value=old("amount"))
        st.caption("以下四项按标签原值填写，无需手动乘份数。")
        energy = st.number_input("能量", min_value=0.0, value=old("energy"))
        macros = {k: c.number_input(t + "（克）", min_value=0.0, value=old(k))
                  for k, t, c in zip(NUTRIENTS[1:], LABELS[1:], st.columns(3))}
        save = st.form_submit_button("按标签换算", type="primary", width="stretch")
    if save:
        if not name.strip() or None in (basis, amount, energy, *macros.values()):
            st.error("请填写名称、标签对应数量、实际摄入量和完整的四项营养。未标明的成分请勿填零。")
            return
        label = Label(name=name, unit=unit, basis=basis, amount=amount,
                      energy=energy, energy_unit=energy_unit, **macros)
        return from_label(label), label, None


def food_name(index):
    food = FOODS[index]
    state = {"raw": "生", "cooked": "熟", "as_is": "成品"}[food["state"]]
    return food["aliases"][0] + " · " + state


def recipe_form(key, previous=None, weights=None):
    st.caption(f"USDA 衍生小表共 {len(FOODS)} 项。按称重时的生熟状态选择，缺少食材请回到普通记录。")
    existing = previous.items if previous else []
    count = st.number_input("食材种数", min_value=1, max_value=len(FOODS), value=len(existing) or 1,
                            key=key+"count")
    share = st.radio("吃下的比例", ["按百分比", "按成品称重"], index=int(bool(weights)),
                     horizontal=True, key=key+"share")
    with st.form(key):
        name = st.text_input("餐食名称", previous.name if previous else "", max_chars=80)
        rows = []
        for i in range(count):
            old = existing[i] if i < len(existing) else None
            index = next((j for j, food in enumerate(FOODS) if old and
                          food["aliases"][0] == old.name and food["state"] == old.state), None)
            a, b = st.columns([3, 2])
            item = a.selectbox(f"食材 {i+1}", range(len(FOODS)), index=index, format_func=food_name)
            grams = b.number_input(f"重量 {i+1}（克）", min_value=0.1, value=old.grams if old else None)
            rows.append((item, grams))
        if share == "按成品称重":
            st.caption("两项均按做好的可食成品称重，扣除容器。原料总重可能与成品不同。")
            a, b = st.columns(2)
            cooked = a.number_input("全部成品（克）", min_value=0.1, value=weights[0] if weights else None)
            eaten = b.number_input("实际吃下（克）", min_value=0.1, value=weights[1] if weights else None)
        else:
            percent = st.number_input("吃了整份配方的百分之几？", min_value=0.1, max_value=100.0,
                                      value=previous.percent if previous and not weights else 100.0)
        full = st.checkbox("已列出完整配方，包含实际用油（如有）")
        save = st.form_submit_button("按配方换算", type="primary", width="stretch")
    if not save:
        return
    if not name.strip() or not full or any(i is None or g is None for i, g in rows):
        st.error("请填全名称、食材和重量，并确认配方完整。")
        return
    if share == "按成品称重":
        if not cooked or not eaten or eaten > cooked:
            st.error("请检查成品和摄入重量。吃下的部分不能超过全部成品。")
            return
        weights = (cooked, eaten)
        percent = eaten / cooked * 100
    else:
        weights = None
    items = [Ingredient(name=FOODS[i]["aliases"][0], state=FOODS[i]["state"], grams=g) for i, g in rows]
    recipe = Recipe(name=name, items=items, percent=percent)
    meal = from_recipe(recipe)
    if weights:
        meal.notes.insert(0, f"吃下 {eaten:g} 克 ÷ 全部成品 {cooked:g} 克 = {percent:g}%。")
    return meal, recipe, weights
