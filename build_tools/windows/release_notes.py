# -*- coding: utf-8 -*-
"""Resolve bilingual GitHub Release notes for the current RELEASE_TAG.

Priority:
1. .github/release-notes/<tag>.md committed with the release (中英双语，沿用历史约定)
2. Generic bilingual fallback body when no per-version notes exist

Writes dist/RELEASE_BODY.md consumed by softprops/action-gh-release (body_path).
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_REPO = "chenxu0818/CXPurePlayer"


def notes_path(root: str, tag: str) -> str:
    return os.path.join(root, ".github", "release-notes", "%s.md" % tag)


def fallback_body(tag: str, repo: str = DEFAULT_REPO) -> str:
    asset = "CXPurePlayer-%s-win-x64.exe" % tag
    en = (
        "# CXPurePlayer %s\n\n"
        "Windows x64 single-file build. Bundles LGPL-licensed libmpv, the Qt runtime "
        "and the Vulkan loader required by libmpv.\n\n"
        "## Downloads\n"
        "- [%s](https://github.com/%s/releases/download/%s/%s)\n"
        "- SHA256SUMS.txt: SHA-256 checksum manifest (verified by the in-app updater)\n"
    ) % (tag, asset, repo, tag, asset)
    zh = (
        "# CXPurePlayer %s\n\n"
        "Windows x64 单文件版，内置 LGPL 版 libmpv、Qt 运行时以及 libmpv 所需的 Vulkan loader。\n\n"
        "## 下载\n"
        "- [%s](https://github.com/%s/releases/download/%s/%s)\n"
        "- SHA256SUMS.txt：安装包 SHA256 校验清单（应用内更新强制校验）\n"
    ) % (tag, asset, repo, tag, asset)
    return en + "---\n\n" + zh


def resolve_body(root: str, tag: str) -> tuple[str, str]:
    path = notes_path(root, tag)
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8-sig") as handle:
            text = handle.read().strip("\r\n")
        if text.strip():
            return text + "\n", path
    return fallback_body(tag), "(fallback)"


def main() -> int:
    tag = (os.environ.get("RELEASE_TAG") or "").strip()
    if not tag:
        print("RELEASE_TAG is not set", file=sys.stderr)
        return 1
    body, source = resolve_body(ROOT, tag)
    out_dir = os.path.join(ROOT, "dist")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "RELEASE_BODY.md")
    with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
    print("[release-notes] tag=%s source=%s bytes=%d" % (tag, source, len(body.encode("utf-8"))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
