"""v1.2.4：同步版本引用（version.py / version_info / spec / README / workflow / 测试断言）。"""
from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(rel):
    path = os.path.join(ROOT, rel)
    raw = open(path, "rb").read()
    crlf = raw.count(b"\r\n") > 0
    with open(path, "r", encoding="utf-8", newline=None) as f:
        return f.read(), crlf, path


def save(text, crlf, path):
    with open(path, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as f:
        f.write(text)


PLAN = {
    "app/version.py": [
        ("产品基线 v1.2.3", "产品基线 v1.2.4", 1),
        ('APP_VERSION = "v1.2.3"', 'APP_VERSION = "v1.2.4"', 1),
        ('APP_VERSION_TAG = "v1.2.3"', 'APP_VERSION_TAG = "v1.2.4"', 1),
    ],
    "build_tools/windows/version_info.txt": [
        ("(1, 2, 3, 0)", "(1, 2, 4, 0)", 2),
        ("'v1.2.3'", "'v1.2.4'", 2),
        ("CXPurePlayer-v1.2.3-win-x64.exe", "CXPurePlayer-v1.2.4-win-x64.exe", 1),
    ],
    "build_tools/windows/build_x64.spec": [
        ("name='CXPurePlayer-v1.2.3-win-x64'", "name='CXPurePlayer-v1.2.4-win-x64'", 1),
    ],
    "README.md": [
        ("# CXPurePlayer v1.2.3", "# CXPurePlayer v1.2.4", 1),
        ("v1.2.0 / v1.2.1 / v1.2.2 / v1.2.3)", "v1.2.0 / v1.2.1 / v1.2.2 / v1.2.3 / v1.2.4)", 1),
        ("Current version: **v1.2.3**", "Current version: **v1.2.4**", 1),
        ("CXPurePlayer-v1.2.3-win-x64.exe", "CXPurePlayer-v1.2.4-win-x64.exe", 2),
    ],
    "README.zh-CN.md": [
        ("# CXPurePlayer v1.2.3", "# CXPurePlayer v1.2.4", 1),
        ("v1.2.0 / v1.2.1 / v1.2.2 / v1.2.3 增强）", "v1.2.0 / v1.2.1 / v1.2.2 / v1.2.3 / v1.2.4 增强）", 1),
        ("当前版本：**v1.2.3**", "当前版本：**v1.2.4**", 1),
        ("CXPurePlayer-v1.2.3-win-x64.exe", "CXPurePlayer-v1.2.4-win-x64.exe", 2),
    ],
    ".github/workflows/release.yml": [
        ("default: 'v1.2.3'", "default: 'v1.2.4'", 1),
        ("e.g. v1.2.3", "e.g. v1.2.4", 1),
    ],
    "tests/test_v120_features.py": [
        ('EXPECTED = "v1.2.3"', 'EXPECTED = "v1.2.4"', 1),
        ('"v1.2.3" in vi', '"v1.2.4" in vi', 1),
        ("name='CXPurePlayer-v1.2.3-win-x64'", "name='CXPurePlayer-v1.2.4-win-x64'", 1),
        ("default: 'v1.2.3'", "default: 'v1.2.4'", 1),
    ],
}

# 历史测试文件中统一的 APP_VERSION 断言
VERSION_TEST_FILES = [
    "tests/test_v1010_features.py",
    "tests/test_v108_features.py",
    "tests/test_v109_features.py",
    "tests/test_v110_features.py",
    "tests/test_v111_features.py",
    "tests/test_v112_features.py",
    "tests/test_v113_features.py",
    "tests/test_v114_diagnostics.py",
    "tests/test_v114_features.py",
    "tests/test_v115_features.py",
    "tests/test_v117_features.py",
    "tests/test_v117_reorder_features.py",
    "tests/test_v118_features.py",
    "tests/test_v118_minwidth.py",
    "tests/test_v119_features.py",
]

for rel, edits in PLAN.items():
    text, crlf, path = load(rel)
    for old, new, expected in edits:
        count = text.count(old)
        if count == 0 and old != new and new in text:
            continue
        assert count == expected, f"{rel}: {old!r} 期望 {expected} 次，实际 {count} 次"
        if old != new:
            text = text.replace(old, new)
    save(text, crlf, path)
    print(f"[bump] {rel} OK")

for rel in VERSION_TEST_FILES:
    text, crlf, path = load(rel)
    count = text.count('"v1.2.3"')
    if count == 0 and '"v1.2.4"' in text:
        print(f"[bump] {rel} already updated")
        continue
    assert count in (1, 2), f"{rel}: 期望 1-2 次 v1.2.3 断言，实际 {count}"
    text = text.replace('"v1.2.3"', '"v1.2.4"')
    save(text, crlf, path)
    print(f"[bump] {rel} OK ({count})")
