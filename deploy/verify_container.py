"""在访客容器中从标准输入运行。不发模型请求，不读个人数据，不写入实际计数表。"""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import os

from yican.demo import demo_mode, open_guest
from yican.examples import example_inputs, YOGURT
from yican.quota import Limits, STORE, Unavailable, demo_key, reserve


def require(value, message):
    if not value:
        raise SystemExit(message)


require(os.geteuid() != 0 and demo_mode("0.0.0.0"), "应用身份或模式不正确")
require(not any(Path(name).exists() for name in (
    ".git", ".local", ".env", ".env.example", "r01",
    ".streamlit/secrets.toml", "tests", "yican/tests", "experiments",
)), "镜像内发现不应部署的路径")
with urlopen("http://127.0.0.1:8501/_stcore/health", timeout=4) as response:
    require(response.status == 200, "服务健康检查失败")
a, _ = open_guest({})
b, _ = open_guest({})
meal, _ = example_inputs(YOGURT)
day = date.today()
a.save("test", day, "早餐", meal)
require(a.entries(day)[0][2].nutrition.kcal == 150 and not b.entries(day), "访客隔离失败")
a.close()
b.close()
Limits.configured()
require(any(line.split()[4] == str(STORE.parent) for line in Path("/proc/self/mountinfo").read_text().splitlines()),
        "未识别独立额度挂载点，请检查容器挂载")
with TemporaryDirectory(dir=STORE.parent) as d:
    check = Path(d) / "test.sqlite3"
    reserve(check, "a", None, Limits(day=1))
    try:
        reserve(check, "b", None, Limits(day=1))
    except Unavailable:
        pass
    else:
        raise SystemExit("额度保护失败")
print("容器健康、访客隔离和额度目录读写正常。演示密钥" + ("已读取，权限未实测" if demo_key() else "未配置，手工模式"))
