#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate the YAML frontmatter the CMS has to read.

Our own builder accepts a forgiving subset of YAML, but Sveltia CMS uses a real
YAML parser: an unquoted colon inside a title makes the whole file fail to load
in the admin. This check runs in CI before the build so that kind of file never
reaches `main`.

Requires PyYAML (installed by the workflow).

Usage: python scripts/check_content.py
"""

import glob
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def frontmatter(path):
    text = path.read_text(encoding="utf-8").lstrip("\ufeff")
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    return text[3:end] if end != -1 else None


def main():
    errors = []

    for raw in sorted(glob.glob(str(ROOT / "content" / "**" / "*.md"), recursive=True)):
        path = Path(raw)
        body = frontmatter(path)
        if body is None:
            errors.append(f"{path.relative_to(ROOT)}: 缺少 frontmatter")
            continue
        try:
            yaml.safe_load(body)
        except yaml.YAMLError as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}".replace("\n", " "))

    for rel in ("content/settings/company.yml", "content/settings/factory.yml"):
        path = ROOT / rel
        if path.is_file():
            try:
                yaml.safe_load(path.read_text(encoding="utf-8"))
            except yaml.YAMLError as exc:
                errors.append(f"{rel}: {exc}".replace("\n", " "))

    if errors:
        print("内容文件的 YAML 有错，后台会读不到：", file=sys.stderr)
        for line in errors:
            print(f"  - {line}", file=sys.stderr)
        print('提示：值里有冒号（:）时要用双引号包起来，例如 '
              'title: "Paper Cups: A Checklist"', file=sys.stderr)
        return 1

    print("内容 YAML 检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
