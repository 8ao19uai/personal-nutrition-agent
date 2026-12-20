"""共享离线样本、模型替身和页面操作。这里不定义测试用例。"""
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from langchain_openai import ChatOpenAI
from PIL import Image
from streamlit.testing.v1 import AppTest

from yican.journal import Journal
from yican.meals.models import Label

APP = str(Path(__file__).resolve().parents[2] / "app.py")


def label(**overrides):
    args = dict(name="样品", unit="克", basis=100, amount=150, energy=418.4,
                energy_unit="千焦", protein_g=5, fat_g=4, carbs_g=11)
    return Label(**(args | overrides))


def model_reply():
    values = dict(kcal=200, protein_g=9, fat_g=8, carbs_g=23)
    return dict(name="模拟餐", portion_g=150, nutrition=values,
                low={k: v * .8 for k, v in values.items()},
                high={k: v * 1.2 for k, v in values.items()},
                assumptions=["用油未知"], question={"text": "吃了多少？", "choices": ["一半", "全部"]})


def picture():
    buffer = BytesIO()
    Image.new("RGB", (16, 16)).save(buffer, format="PNG")
    return buffer.getvalue()


class ModelFixture(unittest.TestCase):
    """只替换 HTTP 响应。保留 LangChain 的工具选择接口、参数校验和实际换算。"""

    def setUp(self):
        self.requests = []
        self.message = {"content": json.dumps(model_reply())}
        client = httpx.Client(transport=httpx.MockTransport(self.respond))
        self.addCleanup(client.close)
        self.model = ChatOpenAI(api_key="fake", model="test", base_url="https://mock.invalid/v1",
                                http_client=client, use_responses_api=False, max_retries=0)

    def respond(self, request):
        self.requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "demo", "object": "chat.completion", "created": 1, "model": "test",
            "choices": [{"index": 0, "message": {"role": "assistant", **self.message},
                         "finish_reason": "tool_calls" if "tool_calls" in self.message else "stop"}]})


class PageFixture(ModelFixture):
    """让个人版页面使用测试专属日记。退出每条测试时还原所有替换并清理文件。"""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, MEAL_MODE="local"))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Journal(Path(folder) / "page.sqlite")
        # 只改默认路径。若替换整个 Journal 类，首次导入的 GuestJournal 可能继承模拟对象。
        original_init = Journal.__init__

        def init_test_journal(db, path=self.store.path):
            original_init(db, path)

        self.enterContext(patch.object(Journal, "__init__", init_test_journal))
        for target, value in [("yican.agent.estimator.read_config", ("fake", "")),
                              ("yican.agent.estimator.ChatOpenAI", self.model)]:
            self.enterContext(patch(target, return_value=value))
        self.app = AppTest.from_file(APP, default_timeout=10).run()
        self.day = self.app.date_input[0].value

    def click(self, label):
        next(b for b in self.app.button if b.label == label).click().run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.app.error, [e.value for e in self.app.error])


def start_page():
    page = AppTest.from_file(APP, default_timeout=10).run()
    assert not page.exception
    return page


def click(page, title):
    next(b for b in page.button if b.label == title).click().run()
    assert not page.exception, page.exception


def switch(page, title):
    page.segmented_control[0].set_value(title).run()
    assert not page.exception, page.exception


def add_label(page):
    switch(page, "精细记录")
    page.text_input[0].input("测试餐")
    for widget, number in zip(page.number_input, [100, 150, 418.4, 5, 4, 11]):
        widget.set_value(float(number))
    click(page, "按标签换算")
    click(page, "确认保存")
