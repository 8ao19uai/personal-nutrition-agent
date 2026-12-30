"""M2-07。默认离线 A/B，--abc 加入真实本机语义检索。真实请求必须显式指定独立数据与上限。"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from contextlib import contextmanager
import shutil
import subprocess
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter

import httpx
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from yican.agent import InputError, estimate
from yican import trace
from yican.config import MODEL, read_config
from yican.recall import MIN_SCORE, SEMANTIC_LIMIT, find
from yican.semantic import REVISION, index
from scripts.m2_report import markdown, score
from yican.journal import Journal
from yican.memory import FoodBook
from scripts.m2_samples import Trial, photos_for
from yican.workflow import advance, question_of, start


def seed(db, rows):
    book = FoodBook(db)
    keys = {}
    for row in rows:
        key = book.put(row.dish)
        keys[row.code] = key
        for version, fact in enumerate(row.facts, 1):
            book.record(key, version, fact, confirm=True)
        if row.revoked:
            book.delete(key, len(row.facts)+1)
    return book, keys


def fixture_response(broken):
    # 与历史和评分答案无关。所有组使用相同响应，仅用于检查流程和评分公式。
    n = {"kcal": 500, "protein_g": 25, "fat_g": 16, "carbs_g": 64}
    result = dict(name="构造餐", portion_g=350, nutrition=n, assumptions=["离线固定输出"],
                  low={k: v*.8 for k, v in n.items()}, high={k: v*1.2 for k, v in n.items()},
                  question=None)
    content = "invalid" if broken else json.dumps(result)
    return httpx.Response(200, json={
        "id": "mock", "object": "chat.completion", "created": 1, "model": "offline",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}]})


class TrialJournal(Journal):
    """校准完成后，所有组共用同一份临时库。禁止写回任何测试结果。"""
    frozen = False

    @contextmanager
    def connect(self):
        with super().connect() as db:
            if self.frozen:
                db.execute("PRAGMA query_only=ON")
            yield db


def run_one(case, group, book, keys, model, photo=None):
    row = dict(code=case.code, scenario=case.scenario, group=group, candidates=[], references=[],
               origins=[], questions=0, choices=0, requests=0, result={}, failure=None,
               measured=case.measured, photo=bool(photo))
    lookup = {v: k for k, v in keys.items()}

    def infer(*args, **kwargs):
        # 产品可以回退。评测不能把回退当作成功的 C 组结果。
        if trace.recorded("semantic_fallback") or trace.recorded("fallback"):
            raise InputError("检索回退，本餐不参与误差比较")
        if row["requests"]:
            raise InputError("超过单餐单组估算上限")
        row["requests"] += 1
        return estimate(*args, model=model, **kwargs)

    began = perf_counter()
    chosen = None
    with trace.collect() as steps:
        try:
            d = start(case.day, "午餐", caption=case.caption, photo=photo, weight=case.weight,
                      query=case.query, book=book, estimate=infer, allow_memory=group != "A",
                      semantic=group == "C")
            if d.get("options"):
                row["questions"] += 1
                row["choices"] = 1
                row["candidates"] = [lookup[c.key] for c in d["options"]]
                chosen = next((c for c in d["options"] if lookup[c.key] == case.choose), None)
                d = advance("choose" if chosen else "ignore", d, estimate=infer, book=book,
                            choice=chosen.key if chosen else "")["draft"]
            if question_of(d):
                row["questions"] += 1
                d = advance("skip", d)["draft"]
            meal = d["meal"]
            chosen = d.get("match")
            grams = meal.estimate.portion_g if meal.estimate else meal.label_grams
            row["result"] = dict(portion_g=grams, **meal.nutrition.model_dump())
        except InputError as exc:
            row["failure"] = str(exc)
            # 唯一精确命中时，若随后估算失败，图不会返回草稿。按同一只读快照还原该条命中。
            if trace.recorded("exact"):
                exact = find(book, case.query, case.caption, case.day, case.weight)
                chosen = exact[0] if len(exact) == 1 else None
        if chosen:
            code = lookup[chosen.key]
            if not row["candidates"]:
                row["candidates"] = [code]
            if trace.recorded("reference"):
                row["references"] = [code]
                row["origins"] = [[e.origin, e.field] for e in chosen.refs.values()]
    events = [s["code"] for s in steps]
    row.update(events=events, tools=events.count("calculate"), completed_tools=events.count("calculated"),
               semantic_queries=events.count("semantic"),
               fallbacks=events.count("semantic_fallback") + events.count("fallback"),
               ms=round((perf_counter()-began)*1000, 2))
    return row


def preflight(trial, live, limit, groups, check):
    if live and check:
        raise ValueError("样本预检不会发送请求，请移除 --live")
    if (live or check) and "替换为" in trial.model_dump_json():
        raise ValueError("请先填写样本模板")
    maximum = len(groups) * len(trial.cases)
    if live and (trial.synthetic or maximum > limit
                 or any(c.truth.basis.startswith(("构造", "测试无效响应")) for c in trial.cases)):
        raise ValueError(f"须使用独立实物样本并显式允许最多 {maximum} 次估算")
    if live and not read_config()[0]:
        raise ValueError("未配置本机百炼密钥")
    return maximum


def evaluate(trial, live=False, limit=0, *, folder=Path("."), abc=False, check=False):
    groups = list("ABC" if abc else "AB")
    maximum = preflight(trial, live, limit, groups, check)
    photos = photos_for(trial, folder)
    report = dict(groups=groups, cases=len(trial.cases), max_calls=maximum, repeats=1,
                  photo_sha256={k: sha256(v).hexdigest() for k, v in photos.items()},
                  synthetic=trial.synthetic, index_ms=None, model=MODEL if live else "offline",
                  mode="真实模型，费用待核对" if live else "固定模拟响应，不能衡量模型效果",
                  policy="候选按 choose 选择，否则跳过。营养追问跳过，无人工纠正。",
                  cost_cny=None if live else 0)
    with TemporaryDirectory() as folder_name:
        db = TrialJournal(Path(folder_name) / "trial.sqlite")
        book, keys = seed(db, trial.calibration)
        db.frozen = True
        if abc:
            began = perf_counter()
            try:
                if not index.search(book, "索引预检"):
                    raise ValueError("没有可用向量")
            except Exception:
                raise ValueError("C 组预检失败。请检查有效菜品、本机权重、向量依赖和本地套接字权限。") from None
            report.update(index_ms=round((perf_counter()-began)*1000, 2), embedding=REVISION,
                          threshold=MIN_SCORE, semantic_limit=SEMANTIC_LIMIT)
        if check:
            return dict(report, mode="预检通过，营养请求 0 次")
        rows = []
        for case in trial.cases:
            for group in groups:
                if live:
                    row = run_one(case, group, book, keys, None, photos.get(case.code))
                else:
                    broken = trial.synthetic and case.code == "bad-response"
                    with httpx.Client(transport=httpx.MockTransport(lambda _: fixture_response(broken))) as client:
                        model = ChatOpenAI(api_key="offline", base_url="https://mock.invalid/v1",
                                           model="offline", http_client=client, max_retries=0,
                                           use_responses_api=False)
                        row = run_one(case, group, book, keys, model, photos.get(case.code))
                rows.append(row)
    return dict(report, summary=score(trial.cases, rows), rows=rows)


def metadata(data):
    root = Path(__file__).resolve().parents[1]
    git = None
    if (root / ".git").exists() and shutil.which("git"):
        git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, text=True, capture_output=True)
    files = [Path(__file__), Path(__file__).with_name("m2_report.py"), Path(__file__).with_name("m2_samples.py")]
    files.extend(sorted((root/"yican").rglob("*.py")))
    files.extend([root/"requirements.txt", root/"requirements-semantic.txt", root/"yican/data/sr_legacy.json"])
    return dict(input_sha256=sha256(data).hexdigest(), git_head=git.stdout.strip() if git else None,
                runner_sha256=sha256(b"".join(f.read_bytes() for f in files)).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--abc", action="store_true", help="增加本机语义检索组")
    parser.add_argument("--check", action="store_true", help="只检查输入和依赖，零营养请求")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--output", type=Path, help="新建本机 JSON 报告和同名 Markdown 报告")
    args = parser.parse_args()
    path = args.data or Path(__file__).with_name("m2_abc.json" if args.abc else "m2_fixture.json")
    try:
        data = path.read_bytes()
        trial = Trial.model_validate_json(data)
        if args.output:
            if args.check or args.output.suffix != ".json":
                parser.error("正式报告请使用新文件名 xxx.json，预检不生成报告")
            human = args.output.with_suffix(".md")
            if (args.output.exists() or human.exists() or args.output.is_symlink()
                    or human.is_symlink() or not args.output.parent.is_dir()):
                parser.error("请选择已有目录和未使用的报告名，避免覆盖旧结果")
        meta = metadata(data)
        report = evaluate(trial, args.live, args.max_calls, folder=path.parent,
                          abc=args.abc, check=args.check)
        report.update(meta)
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            for target, content in [(args.output, payload), (human, markdown(report))]:
                with target.open("x", encoding="utf-8") as f:
                    target.chmod(0o600)
                    f.write(content)
            print(report["mode"], "已生成", args.output, human)
        else:
            print(payload)
    except ValidationError as exc:
        # 不回显输入内容，保留自定义样本校验原因，方便填写模板。
        parser.error(str([(e["loc"], e["msg"] if e["type"] == "value_error" else e["type"])
                          for e in exc.errors()]))
    except (InputError, ValueError) as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error):
        parser.error("读写失败，请检查样本、报告目录与临时数据库权限")


if __name__ == "__main__":
    main()
