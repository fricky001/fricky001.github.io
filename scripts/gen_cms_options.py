#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_cms_options.py
──────────────────
把 scripts/data/categories.json 的产品分类同步到 admin/config.yml 的下拉选单。

分类只有一份真相来源（categories.json），后台设置档的选项是产出的，
不要手改——改了下次执行本脚本就会被覆盖。

用法：
  python3 scripts/gen_cms_options.py            # 写入 admin/config.yml
  python3 scripts/gen_cms_options.py --check    # 只检查是否同步（CI 用）
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATEGORIES = ROOT / "scripts" / "data" / "categories.json"
CONFIG = ROOT / "admin" / "config.yml"

START = "# >>> CATEGORY_OPTIONS_START"
END = "# <<< CATEGORY_OPTIONS_END"


def load_categories():
    if not CATEGORIES.is_file():
        sys.exit(f"找不到分类档：{CATEGORIES}")
    data = json.loads(CATEGORIES.read_text(encoding="utf-8"))
    seen = set()
    for cat in data:
        for key in ("slug", "name", "description"):
            if not str(cat.get(key, "")).strip():
                sys.exit(f"{CATEGORIES.name}：有分类缺少 {key}")
        if cat["slug"] in seen:
            sys.exit(f"{CATEGORIES.name}：分类 slug 重复：{cat['slug']}")
        seen.add(cat["slug"])
    return data


def render_options(categories, indent=8):
    pad = " " * indent
    lines = [f"{pad}options:"]
    for cat in categories:
        lines.append(f'{pad}  - {{ label: "{cat["name"]}", value: "{cat["slug"]}" }}')
    return "\n".join(lines)


def splice(text, block):
    lines = text.split("\n")
    try:
        i = next(n for n, l in enumerate(lines) if START in l)
        j = next(n for n, l in enumerate(lines) if END in l)
    except StopIteration:
        sys.exit(f"{CONFIG.name} 找不到 {START} / {END} 标记")
    if j <= i:
        sys.exit(f"{CONFIG.name} 的标记顺序颠倒")
    return "\n".join(lines[:i + 1] + block.split("\n") + lines[j:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true",
                    help="只检查是否同步，不写档（不同步时以非零结束码离开）")
    args = ap.parse_args()

    categories = load_categories()
    current = CONFIG.read_text(encoding="utf-8")
    updated = splice(current, render_options(categories))

    if args.check:
        if current != updated:
            print("admin/config.yml 的分类选项与 categories.json 不同步，"
                  "请执行 python scripts/gen_cms_options.py", file=sys.stderr)
            return 1
        print(f"已同步（{len(categories)} 个分类）")
        return 0

    if current == updated:
        print(f"选项已是最新（{len(categories)} 个分类），未变更")
        return 0
    CONFIG.write_text(updated, encoding="utf-8")
    print(f"已更新 admin/config.yml：{len(categories)} 个分类")
    return 0


if __name__ == "__main__":
    sys.exit(main())
