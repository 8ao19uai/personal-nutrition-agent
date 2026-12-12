"""R-01 命令行入口。默认只检查本地文件，--run 才请求模型。"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .evaluate import compare_cases, make_reference, paired_metrics, parse_estimate, summarize_arm
from .food_lookup import DATA_FILE, load_foods
from .model_client import (
    BASE_URL, IMAGE_MAX_PIXELS, MODEL, PROMPTS, REQUEST_SETTINGS,
    ModelError, request_estimate, validate_base_url,
)


ROOT = Path(__file__).parent
SAMPLES = ROOT / "samples"
RETRY_BUDGET = 2


def read_config(path):
    """读取项目的 KEY=VALUE 配置。未填的字段可从环境变量取得。"""
    settings = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key in ("DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL"):
                settings[key] = value.strip().strip("'\"")
    api_key = settings.get("DASHSCOPE_API_KEY") or os.environ.get("DASHSCOPE_API_KEY", "")
    base_url = settings.get("DASHSCOPE_BASE_URL") or os.environ.get("DASHSCOPE_BASE_URL") or BASE_URL
    return api_key, validate_base_url(base_url.rstrip("/"))


def get_photo(filename):
    if not isinstance(filename, str) or not filename:
        raise ValueError("请填写照片文件名")
    folder = (SAMPLES / "photos").resolve()
    path = (folder / filename).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError(f"找不到照片 {filename}")
    with path.open("rb") as file:
        signature = file.read(8)
    if path.suffix.lower() == ".png" and signature == b"\x89PNG\r\n\x1a\n":
        return path
    if path.suffix.lower() in (".jpg", ".jpeg") and signature.startswith(b"\xff\xd8\xff"):
        return path
    raise ValueError(f"{filename} 的内容与 JPG/PNG 扩展名不一致")


def check_samples(manifest, foods, *, image_only=False):
    rows = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError("R-01 试跑清单需要四份样本")
    prepared, errors = [], []
    seen_ids, seen_images = set(), set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            errors.append(f"样本 {index} 应填写为一个对象")
            continue
        sample_id, caption, kind = row.get("id"), row.get("caption"), row.get("kind")
        if not isinstance(sample_id, str) or not sample_id or sample_id in seen_ids:
            errors.append(f"样本 {index} 的 ID 需要非空且唯一")
            continue
        seen_ids.add(sample_id)
        if not isinstance(caption, str) or kind not in ("single", "mixed"):
            errors.append(f"{sample_id}：caption 需要文本，kind 需为 single 或 mixed")
            continue
        if not image_only and re.search(r"\d\s*(?:克|千卡|大卡|千焦|g\b|kcal\b|kj\b)", caption, re.I):
            errors.append(f"{sample_id}：描述中含有克重或能量，请移到本地参考字段")
        photo = reference = None
        try:
            photo = get_photo(row.get("image"))
            digest = hashlib.sha256(photo.read_bytes()).hexdigest()
            if digest in seen_images:
                errors.append(f"{sample_id}：照片内容与另一份样本相同，请核对")
            seen_images.add(digest)
        except ValueError as exc:
            errors.append(f"{sample_id}：{exc}")
        try:
            reference = make_reference(row, foods, SAMPLES / "evidence")
        except ValueError as exc:
            errors.append(f"{sample_id}：{exc}")
        if photo is not None and reference is not None:
            prepared.append({
                "id": sample_id, "kind": kind, "caption": "" if image_only else caption.strip(),
                "photo": photo, "image_sha256": digest,
                "reference": reference,
            })
    return prepared, errors


def save_report(path, report):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)


def meets_pilot_target(rows):
    """建议的参考证据门槛，预检和实测使用同一口径。"""
    return (
        len(rows) >= 3
        and any(row["kind"] == "mixed" for row in rows)
        and any(row["reference"]["source"] == "package_label" for row in rows)
    )


def finalize_report(report):
    cases = report["cases"]
    report["paired_metrics_by_reference"] = compare_cases(cases)
    report["paired_metrics_by_kind"] = {
        kind: paired_metrics([case for case in cases if case["kind"] == kind])
        for kind in ("single", "mixed")
    }
    report["summary"] = {arm: summarize_arm(cases, arm) for arm in ("A", "B")}
    complete_pairs = [
        case for case in cases
        if all("kcal" in errors for errors in case["absolute_error"].values())
    ]
    report["nutrition_pairs"] = [case["id"] for case in complete_pairs]
    report["meets_proposed_pair_count"] = meets_pilot_target(complete_pairs)


def run_trial(samples, dataset, api_key, base_url):
    directory = ROOT / "results"
    directory.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"pilot-{stamp}-{uuid4().hex[:8]}.json"
    cases = [
        {
            "id": sample["id"], "kind": sample["kind"], "caption": sample["caption"],
            "image": sample["photo"].name,
            "image_sha256": sample["image_sha256"],
            "input_mode": "photo_caption" if sample["caption"] else "photo_only",
            "reference": sample["reference"], "arms": {},
        }
        for sample in samples
    ]
    report = {
        "status": "running",
        "model": MODEL,
        "base_url": base_url,
        "settings": REQUEST_SETTINGS,
        "image_max_pixels": IMAGE_MAX_PIXELS,
        "system_prompts": PROMPTS,
        "food_source": dataset["origin"],
        "food_source_csv_sha256": dataset["retrieved_csv_sha256"],
        "food_table_sha256": hashlib.sha256(DATA_FILE.read_bytes()).hexdigest(),
        "call_attempts": 0,
        "cases": cases,
    }
    save_report(path, report)
    print(f"结果保存到 {path}")
    retries_left = RETRY_BUDGET
    try:
        for sample, case in zip(samples, cases):
            for arm in ("A", "B"):
                result = {"attempts": []}
                case["arms"][arm] = result
                while True:
                    if hashlib.sha256(sample["photo"].read_bytes()).hexdigest() != case["image_sha256"]:
                        raise ValueError(f"{case['id']} 的照片在预检后发生变化，请重新核对")
                    start = time.monotonic()
                    attempt = {"status": "requested"}
                    result["attempts"].append(attempt)
                    report["call_attempts"] += 1
                    save_report(path, report)
                    try:
                        response = request_estimate(
                            arm, sample["photo"], sample["caption"], api_key, base_url
                        )
                        attempt.update(response)
                        result["estimate"] = parse_estimate(arm, response["raw"], dataset["foods"])
                        attempt["status"] = "ok"
                    except (ModelError, ValueError, TypeError) as exc:
                        failure = "api_error" if isinstance(exc, ModelError) else "invalid_response"
                        attempt.update(status="error", error=str(exc), failure_type=failure)
                        retryable = not isinstance(exc, ModelError) or exc.retryable
                        if not retryable:
                            report["status"] = "api_error"
                            return path, report["status"]
                        if retries_left:
                            retries_left -= 1
                            continue
                    finally:
                        attempt["elapsed_seconds"] = round(time.monotonic() - start, 3)
                        save_report(path, report)
                    break
        report["status"] = "completed"
        if any("estimate" not in result for case in cases for result in case["arms"].values()):
            report["status"] = "partial_failure"
    except KeyboardInterrupt:
        report["status"] = "interrupted"
    except (OSError, ValueError) as exc:
        report["status"] = "input_error"
        report["error"] = str(exc)
    finally:
        finalize_report(report)
        save_report(path, report)
        for arm, summary in report["summary"].items():
            print(f"{arm} 组完整营养结果 {summary['complete']}/{summary['planned']}，"
                  f"共请求 {summary['requests']} 次")
        print(f"可配对比较热量的样本 {len(report['nutrition_pairs'])}/{len(cases)}")
    return path, report["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只检查本地配置和四份样本")
    mode.add_argument("--run", action="store_true", help="提交照片，运行百炼 A/B 对照")
    parser.add_argument("--image-only", action="store_true", help="两组同时忽略菜名描述，仅用照片和通用指令")
    parser.add_argument("--samples", type=Path, default=SAMPLES / "pilot.json")
    args = parser.parse_args()

    try:
        api_key, base_url = read_config(ROOT / ".env")
        dataset = load_foods()
        samples, errors = check_samples(args.samples, dataset["foods"], image_only=args.image_only)
    except (OSError, ValueError) as exc:
        print(f"预检失败：{exc}", file=sys.stderr)
        return 1
    print(f"模型 {MODEL}，已载入 {len(dataset['foods'])} 条本地成分记录")
    print("API Key 已配置（本地检查）" if api_key else "API Key 尚未配置")
    for sample in samples:
        reference = sample["reference"]
        description = sample["caption"] or "仅照片"
        print(f"{sample['id']}：{description}，参考类型 {reference['source']}")
        for warning in reference.get("issues", []):
            print(f"  仅评重量。{warning}")
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    references = [sample for sample in samples if sample["reference"]["nutrition"] is not None]
    if not meets_pilot_target(references):
        print("现有证据无法满足建议的三份营养配对门槛，请核对配方、混合菜及独立标签。")
    if len({bool(row["caption"]) for row in samples}) > 1:
        print("样本同时有纯图片和带描述的输入，建议统一为一种条件。")
    if not args.run:
        print("四份样本通过本地检查。未发出模型请求。")
        return 0
    if not api_key:
        print("请先在 r01/.env 配置 DASHSCOPE_API_KEY", file=sys.stderr)
        return 1
    path, status = run_trial(samples, dataset, api_key, base_url)
    print(f"试跑状态 {status}，报告 {path}")
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
