"""v1.2.2：同步 README / release workflow 的版本引用（带替换次数校验）。"""
from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLAN = {
    "README.md": [
        ("# CXPurePlayer v1.2.1", "# CXPurePlayer v1.2.2", 1),
        ("v1.2.0 / v1.2.1)", "v1.2.0 / v1.2.1 / v1.2.2)", 1),
        ("Current version: **v1.2.1**", "Current version: **v1.2.2**", 1),
        ("CXPurePlayer-v1.2.1-win-x64.exe", "CXPurePlayer-v1.2.2-win-x64.exe", 2),
    ],
    "README.zh-CN.md": [
        ("# CXPurePlayer v1.2.1", "# CXPurePlayer v1.2.2", 1),
        ("v1.2.0 / v1.2.1 增强）", "v1.2.0 / v1.2.1 / v1.2.2 增强）", 1),
        ("当前版本：**v1.2.1**", "当前版本：**v1.2.2**", 1),
        ("CXPurePlayer-v1.2.1-win-x64.exe", "CXPurePlayer-v1.2.2-win-x64.exe", 2),
    ],
    ".github/workflows/release.yml": [
        ("default: 'v1.2.1'", "default: 'v1.2.2'", 1),
        ("e.g. v1.2.1", "e.g. v1.2.2", 1),
    ],
    "tests/test_v120_features.py": [
        ('EXPECTED = "v1.2.1"', 'EXPECTED = "v1.2.2"', 1),
        ('"v1.2.1" in vi', '"v1.2.2" in vi', 1),
        ("name='CXPurePlayer-v1.2.1-win-x64'", "name='CXPurePlayer-v1.2.2-win-x64'", 1),
        ("default: 'v1.2.1'", "default: 'v1.2.2'", 1),
    ],
}

for rel, edits in PLAN.items():
    path = os.path.join(ROOT, rel)
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    for old, new, expected in edits:
        count = text.count(old)
        assert count == expected, f"{rel}: {old!r} 期望 {expected} 次，实际 {count} 次"
        text = text.replace(old, new)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print(f"[bump] {rel} OK")
