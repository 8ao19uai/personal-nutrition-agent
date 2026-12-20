"""一餐离线检查。由 ./check.sh 在清空凭据的环境中启动。"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


def offline_only(event, args):
    """在当前 Python 进程阻止误连外网和误开正式 SQLite。代理测试只用回环地址。"""
    if event == "socket.getaddrinfo":
        host = args[0]
    elif event == "socket.connect":
        host = args[1][0]
    elif event == "sqlite3.connect":
        if args[0] != ":memory:" and Path(args[0]).resolve().is_relative_to(Path.cwd()):
            raise RuntimeError("测试只能在临时目录建库，请检查 Journal 或额度账本路径")
        return
    else:
        return
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise RuntimeError("离线测试禁止外部网络连接")


class Result(unittest.TextTestResult):
    # 直接统计成功事件。子测试和类初始化错误可能让“总数减错误数”失真。
    passed = 0

    def addSuccess(self, test):
        self.passed += 1
        super().addSuccess(test)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true", help="列出每条测试")
    parser.add_argument("--strict", action="store_true", help="有跳过项时也返回非零状态")
    args = parser.parse_args()
    sys.addaudithook(offline_only)
    runner = unittest.TextTestRunner(resultclass=Result, verbosity=2 if args.verbose else 1)
    ok = True
    passed = failed = errors = skipped = 0
    for folder in ("tests/app", "tests/deploy"):
        print(f"\n[{folder}]", flush=True)
        # 使用完整包名导入，和 VS Code 从根目录发现的测试保持同一编号。
        suite = unittest.TestLoader().discover(folder, pattern="test_*.py", top_level_dir=".")
        if not suite.countTestCases():
            print("未发现测试，请检查目录和文件名。", file=sys.stderr)
            ok = False
            continue
        result = runner.run(suite)
        ok = ok and result.wasSuccessful()
        passed += result.passed
        failed += len(result.failures)
        errors += len(result.errors)
        skipped += len(result.skipped)
        for test, reason in result.skipped:
            print(f"跳过 {test.id()}  {reason}")
        print(f"通过 {result.passed}，失败 {len(result.failures)}，错误 {len(result.errors)}，"
              f"跳过 {len(result.skipped)}", flush=True)

    # 预检在临时目录中加载实际发布清单，独立计分，不重复统计为单元测试。
    print("\n[发布预检]", flush=True)
    preflight = subprocess.run([sys.executable, "-m", "deploy.preflight"])
    print(f"合计通过 {passed}，失败 {failed}，错误 {errors}，跳过 {skipped}。"
          f"发布预检{'通过' if preflight.returncode == 0 else '失败'}。")
    if args.strict and skipped:
        print("严格模式要求所有测试都运行。", file=sys.stderr)
        return 1
    return 0 if ok and preflight.returncode == 0 else 1


if __name__ == "__main__":
    with TemporaryDirectory() as home:
        os.environ["HOME"] = home
        raise SystemExit(main())
