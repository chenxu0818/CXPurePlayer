"""v1.2.3：同步版本引用（version.py / version_info / spec / README / workflow 测试断言）。"""
from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLAN = {
    "app/version.py": [
        ("产品基线 v1.2.2", "产品基线 v1.2.3", 1),
        ('APP_VERSION = "v1.2.2"', 'APP_VERSION = "v1.2.3"', 1),
        ('APP_VERSION_TAG = "v1.2.2"', 'APP_VERSION_TAG = "v1.2.3"', 1),
    ],
    "build_tools/windows/version_info.txt": [
        ("(1, 2, 2, 0)", "(1, 2, 3, 0)", 2),
        ("'v1.2.2'", "'v1.2.3'", 2),
        ("CXPurePlayer-v1.2.2-win-x64.exe", "CXPurePlayer-v1.2.3-win-x64.exe", 1),
    ],
    "build_tools/windows/build_x64.spec": [
        ("name='CXPurePlayer-v1.2.2-win-x64'", "name='CXPurePlayer-v1.2.3-win-x64'", 1),
    ],
    "README.md": [
        ("# CXPurePlayer v1.2.2", "# CXPurePlayer v1.2.3", 1),
        ("v1.2.0 / v1.2.1 / v1.2.2)", "v1.2.0 / v1.2.1 / v1.2.2 / v1.2.3)", 1),
        ("Current version: **v1.2.2**", "Current version: **v1.2.3**", 1),
        ("CXPurePlayer-v1.2.2-win-x64.exe", "CXPurePlayer-v1.2.3-win-x64.exe", 2),
        ("qwindows, qico, qjpeg, and style plugins", "qwindows, qico, qjpeg, qwebp, and style plugins", 1),
    ],
    "README.zh-CN.md": [
        ("# CXPurePlayer v1.2.2", "# CXPurePlayer v1.2.3", 1),
        ("v1.2.0 / v1.2.1 / v1.2.2 增强）", "v1.2.0 / v1.2.1 / v1.2.2 / v1.2.3 增强）", 1),
        ("当前版本：**v1.2.2**", "当前版本：**v1.2.3**", 1),
        ("CXPurePlayer-v1.2.2-win-x64.exe", "CXPurePlayer-v1.2.3-win-x64.exe", 2),
        ("qwindows、qico、qjpeg、样式插件", "qwindows、qico、qjpeg、qwebp、样式插件", 1),
    ],
    ".github/workflows/release.yml": [
        ("default: 'v1.2.3'", "default: 'v1.2.3'", 1),
        ("e.g. v1.2.3", "e.g. v1.2.3", 1),
    ],
    "tests/test_v120_features.py": [
        ('EXPECTED = "v1.2.2"', 'EXPECTED = "v1.2.3"', 1),
        ('"v1.2.2" in vi', '"v1.2.3" in vi', 1),
        ("name='CXPurePlayer-v1.2.2-win-x64'", "name='CXPurePlayer-v1.2.3-win-x64'", 1),
        ("default: 'v1.2.2'", "default: 'v1.2.3'", 1),
    ],
}

for rel, edits in PLAN.items():
    path = os.path.join(ROOT, rel)
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    for old, new, expected in edits:
        count = text.count(old)
        if count == 0 and old != new and new in text:
            # 幂等：此前已应用过该替换
            continue
        assert count == expected, f"{rel}: {old!r} 期望 {expected} 次，实际 {count} 次"
        if old != new:
            text = text.replace(old, new)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print(f"[bump] {rel} OK")
