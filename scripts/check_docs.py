"""校验仓库 Markdown 的本地行内链接和常用标题锚点，不联网。"""
import re
from functools import cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def prose(path):
    fence = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        marker = line.lstrip()[:3]
        if fence:
            if marker == fence:
                fence = None
        elif marker in ("```", "~~~"):
            fence = marker
        else:
            yield number, line


@cache
def anchors(path):
    # 只覆盖本仓库的常用 ATX 标题，如 “M1 · 一餐” 对应 “m1--一餐”。
    seen = set()
    for _, line in prose(path):
        heading = re.match(r"^#{1,6}\s+(.+)", line)
        if not heading:
            continue
        slug = re.sub(r"[^\w -]", "", heading[1].strip().lower()).replace(" ", "-")
        key = slug
        index = 0
        while key in seen:
            index += 1
            key = f"{slug}-{index}"
        seen.add(key)
    return seen


def main():
    count = errors = 0
    for folder in (ROOT, ROOT / "docs", ROOT / "deploy"):
        for path in sorted(folder.glob("*.md")):
            for line, text in prose(path):
                for link in LINK.findall(re.sub(r"`[^`]*`", "", text)):
                    url = urlsplit(link)
                    if url.scheme or url.netloc:
                        continue
                    count += 1
                    target = (path.parent / unquote(url.path)).resolve() if url.path else path
                    if not target.is_relative_to(ROOT) or not target.exists():
                        reason = "路径无效"
                    elif (target.suffix == ".md" and target.is_file() and url.fragment
                          and unquote(url.fragment) not in anchors(target)):
                        reason = "标题不存在"
                    else:
                        continue
                    print(f"{path.relative_to(ROOT)}:{line} {reason} {link}")
                    errors += 1
    print(f"仓库内链接 {count} 个，错误 {errors} 个")
    return int(errors > 0 or count == 0)


if __name__ == "__main__":
    raise SystemExit(main())
