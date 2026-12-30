"""只在临时目录检查候选文件集。不会构建镜像、启动公网服务或访问模型。"""
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
# 只支持本项目当前的精确路径子集，不模拟 Docker 的通用规则。
ALLOWED = re.compile(
    r"(?:app\.py|requirements\.txt|\.streamlit/config\.toml"
    r"|yican/(?:__init__|config|demo|examples|foods|quota|journal|memory|discovery|recall|semantic|workflow|checkpoints|trace)\.py|yican/ui/style\.css"
    r"|yican/agent/(?:__init__|errors|estimator|images|parsing|prompts|tools)\.py"
    r"|yican/meals/(?:__init__|models|calculations)\.py"
    r"|yican/ui/(?:__init__|history|library|discovery|precise|presentation|recording|review|resume|session|targets)\.py"
    r"|yican/data/sr_legacy\.json)"
)
SECRET = re.compile(rb"(?i)\bsk-[a-z0-9_-]{16,}|-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")


def manifest(root):
    lines = [line.strip() for line in (root / ".dockerignore").read_text().splitlines()]
    rules = [line for line in lines if line and not line.startswith("#")]
    if not rules or rules[0] != "**":
        raise ValueError("缺少默认排除规则")
    files = []
    for rule in rules[1:]:
        if not rule.startswith("!") or not ALLOWED.fullmatch(rule[1:]):
            raise ValueError("白名单含未核准的路径或通配符")
        files.append(rule[1:])
    if not files or len(set(files)) != len(files):
        raise ValueError("文件清单为空或重复")
    return files


def stage(root, dest):
    files = manifest(root)
    for name in files:
        src = root
        for part in PurePosixPath(name).parts:
            src = src / part
            if src.is_symlink():
                raise ValueError(f"不允许符号链接 {name}")
        if not src.is_file():
            raise ValueError(f"缺失 {name}")
        data = src.read_bytes()
        if SECRET.search(data):
            raise ValueError(f"发现疑似密钥，停止检查 {name}")
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return files


# 新进程只导入候选目录的业务代码。临时 HOME 和干净环境避免读取开发者凭据。
PROBE = """
import os
import resource
import sys
from pathlib import Path

def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("预检禁止联网")

sys.addaudithook(offline)
sys.path.insert(0, str(Path.cwd()))
from streamlit.testing.v1 import AppTest
from yican.agent import InputError, estimate
from yican.foods import FOODS
from yican.journal import DEFAULT_DB

if len(FOODS) != 15 or DEFAULT_DB.resolve().parent.parent != Path.cwd():
    raise RuntimeError("成分表或临时数据库路径异常")
try:
    estimate("仅检查无密钥处理")
except InputError as exc:
    if "未配置" not in str(exc):
        raise
else:
    raise RuntimeError("无密钥没有停止模型调用")
app = AppTest.from_file(str(Path.cwd() / "app.py"), default_timeout=15).run()
if app.exception or not app.file_uploader:
    raise RuntimeError("首页离线加载失败")
app.segmented_control[0].set_value("精细记录").run()
if app.exception or not any(b.label == "按标签换算" for b in app.button):
    raise RuntimeError("精细记录入口不可用")
print("本机 AppTest 首页、精细入口、15 条数据和无密钥分支正常")
os.environ.update(MEAL_MODE="demo", DEMO_DASHSCOPE_API_KEY="")
guest = AppTest.from_file(str(Path.cwd() / "app.py"), default_timeout=15).run()
for title in ("酸奶标签", "确认保存"):
    next(b for b in guest.button if b.label == title).click().run()
rows = guest.session_state["guest_db"].entries(guest.date_input[0].value)
if guest.exception or len(rows) != 1 or rows[0][2].nutrition.kcal != 150:
    raise RuntimeError("演示版构造样本保存失败")
print("访客版无密钥示例已保存，150 千卡")
if sys.platform.startswith("linux"):
    print(f"单次测试进程峰值 RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.1f} MiB")
"""


def main():
    with TemporaryDirectory() as folder:
        dest = Path(folder)
        files = stage(ROOT, dest)
        print(f"已按清单提取 {len(files)} 个文件，共 {sum((dest / f).stat().st_size for f in files)} 字节", flush=True)
        subprocess.run([sys.executable, "-I", "-B", "-c", PROBE], cwd=dest, check=True, timeout=60,
                       env={"HOME": folder, "LANG": "C.UTF-8", "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"})
    print("临时目录已清理。仅完成离线预检，本脚本不验证真实容器、代理、账单和公网访问。")


if __name__ == "__main__":
    main()
