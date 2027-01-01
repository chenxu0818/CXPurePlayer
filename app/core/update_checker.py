"""在线更新检查与下载（v1.0.8）。

逻辑参考 RipToolkits 的设置页更新检查：GitHub Releases API 取最新版，
比较版本后询问下载，下载到 EXE 同目录，再询问是否退出并启动新版。
网络操作全部放到 QThread，绝不阻塞 UI；TLS 校验始终开启，证书失败时
仅绕过系统代理重试一次（不关闭校验）。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import ssl
import urllib.parse
import urllib.request

from PySide6.QtCore import QThread, Signal

from .i18n import tr
from .logger import log_error, log_info
from ..version import APP_VERSION_TAG

# 项目仓库固定为 CXPurePlayer，无需用户配置。
_REPO_OWNER = "chenxu0818"
_REPO_NAME = "CXPurePlayer"
_RELEASES_URL = (
    f"https://api.github.com/repos/{_REPO_OWNER}/{_REPO_NAME}/releases/latest"
)

# 更新包下载地址只允许 GitHub 官方域名（HTTPS），避免响应被篡改后下载任意
# 地址（含 file:// 本地路径或内网地址）。
_TRUSTED_DOWNLOAD_HOSTS = frozenset({
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})
# GitHub API 响应与校验文件读取上限，防止异常响应耗尽内存。
_MAX_JSON_BYTES = 1024 * 1024
_MAX_CHECKSUM_BYTES = 256 * 1024
# 安装包下载上限（当前约 80 MB，留足余量），防止写满磁盘。
MAX_DOWNLOAD_BYTES = 400 * 1024 * 1024
# Release 中用于校验安装包完整性的 SHA256 清单资产名（小写比较）。
_CHECKSUM_ASSET_NAMES = ("sha256sums.txt", "sha256sum.txt")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def version_tuple(text: str) -> tuple:
    """把 v1.0.8 这类标签转成可比较的数字元组 (1, 0, 8)。"""
    parts = re.findall(r"\d+", text or "")
    return tuple(int(part) for part in parts[:3]) if parts else (0,)


def is_cert_error(exc: BaseException) -> bool:
    """识别嵌套在 urllib 异常里的 TLS 校验失败。"""
    current = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return True
        if "CERTIFICATE_VERIFY_FAILED" in str(current):
            return True
        current = current.__cause__ or current.__context__
    return False


def build_opener(use_proxy: bool):
    """仅控制是否使用系统代理；从不关闭 TLS 校验。"""
    handlers = []
    if not use_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": "CXPurePlayer"})


def is_trusted_download_url(url: str) -> bool:
    """只允许 HTTPS 且主机属于 GitHub 官方域名。"""
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host in _TRUSTED_DOWNLOAD_HOSTS


def _safe_asset_name(name: str) -> str:
    """资产文件名不得含路径分隔符或穿越，避免拼出目录外路径。"""
    text = str(name or "").strip()
    if not text or text in (".", ".."):
        return ""
    if any(ch in text for ch in ("/", "\\", "\x00", ":")):
        return ""
    if ".." in text:
        return ""
    return text


def windows_asset(data: dict) -> tuple[str, str]:
    """从 Release 数据中挑出 Windows x64 EXE 资产。"""
    for asset in data.get("assets") or []:
        name = _safe_asset_name(asset.get("name") or "")
        lowered = name.lower()
        if lowered.endswith(".exe") and (
            "win-x64" in lowered or "win64" in lowered or "windows" in lowered
        ):
            return str(asset.get("browser_download_url") or ""), name
    return "", ""


def checksum_asset(data: dict) -> tuple[str, str]:
    """从 Release 数据中挑出 SHA256 校验清单资产。"""
    for asset in data.get("assets") or []:
        name = _safe_asset_name(asset.get("name") or "")
        if name.lower() in _CHECKSUM_ASSET_NAMES:
            return str(asset.get("browser_download_url") or ""), name
    return "", ""


def parse_checksum(text: str, asset_name: str) -> str:
    """从 ``<sha256>  <文件名>`` 清单中取出目标资产的小写 SHA256；没有返回空串。"""
    target = (asset_name or "").strip().lower()
    tokens = []
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        digest = parts[0].lower()
        if not _SHA256_RE.match(digest):
            continue
        if len(parts) == 1:
            tokens.append(digest)
            continue
        filename = parts[-1].lstrip("*").strip().lower()
        if filename == target:
            return digest
    # 兼容清单里只写一行裸哈希的情况。
    if len(tokens) == 1:
        return tokens[0]
    return ""


def _read_limited(response, limit: int) -> bytes:
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("响应内容超出大小上限")
    return data


class UpdateChecker(QThread):
    """检查最新版本。result: (kind, text)；found: (tag, url, asset_name, sha256)。"""

    result = Signal(str, str)
    found = Signal(str, str, str, str)

    def _fetch_raw(self, use_proxy: bool, url: str, limit: int) -> bytes:
        with build_opener(use_proxy).open(request(url), timeout=12) as response:
            return _read_limited(response, limit)

    def _fetch_json(self, url: str) -> dict:
        try:
            raw = self._fetch_raw(True, url, _MAX_JSON_BYTES)
        except Exception as exc:
            if not is_cert_error(exc):
                raise
            log_info("[更新] 证书校验失败，绕过系统代理重试一次（不关闭校验）")
            raw = self._fetch_raw(False, url, _MAX_JSON_BYTES)
        return json.loads(raw.decode("utf-8"))

    def _fetch_checksum_text(self, url: str) -> str:
        try:
            raw = self._fetch_raw(True, url, _MAX_CHECKSUM_BYTES)
        except Exception as exc:
            if not is_cert_error(exc):
                raise
            log_info("[更新] 校验文件证书校验失败，绕过系统代理重试一次")
            raw = self._fetch_raw(False, url, _MAX_CHECKSUM_BYTES)
        return raw.decode("utf-8", "replace")

    def run(self) -> None:
        try:
            data = self._fetch_json(_RELEASES_URL)
            latest = str(data.get("tag_name") or "").strip()
            if not latest:
                raise ValueError("no release found")
            if version_tuple(latest) > version_tuple(APP_VERSION_TAG):
                url, asset_name = windows_asset(data)
                expected = ""
                if url and asset_name:
                    if not is_trusted_download_url(url):
                        raise ValueError(tr("更新包地址不可信"))
                    sha_url, _sha_name = checksum_asset(data)
                    if not sha_url or not is_trusted_download_url(sha_url):
                        self.result.emit("error", tr("未找到更新校验文件"))
                        return
                    expected = parse_checksum(
                        self._fetch_checksum_text(sha_url), asset_name
                    )
                    if not expected:
                        self.result.emit("error", tr("未找到更新校验文件"))
                        return
                self.result.emit("warning", tr("发现新版本") + f"：{latest}")
                self.found.emit(latest, url, asset_name, expected)
            else:
                self.result.emit("success", tr("已是最新版本"))
        except Exception as exc:
            log_error(f"[更新] 检查失败：{exc}")
            if is_cert_error(exc):
                self.result.emit("cert", tr("证书验证失败"))
            else:
                self.result.emit("error", tr("检查更新失败").format(error=str(exc)))


class UpdateDownloader(QThread):
    """把新版 EXE 下载到同目录，并校验 SHA256 与大小。进度 0-100，完成后给出保存路径。"""

    progress = Signal(int)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, url: str, target: str, expected_sha256: str = "", parent=None):
        super().__init__(parent)
        self.url = url
        self.target = target
        self.expected_sha256 = str(expected_sha256 or "").strip().lower()
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def _open(self, use_proxy: bool):
        return build_opener(use_proxy).open(request(self.url), timeout=60)

    def run(self) -> None:
        temp = self.target + ".part"
        try:
            if not is_trusted_download_url(self.url):
                raise ValueError(tr("更新包地址不可信"))
            if not _SHA256_RE.match(self.expected_sha256):
                raise ValueError(tr("未找到更新校验文件"))
            try:
                response = self._open(True)
            except Exception as exc:
                if not is_cert_error(exc):
                    raise
                log_info("[更新] 下载证书校验失败，绕过系统代理重试一次")
                response = self._open(False)
            digest = hashlib.sha256()
            with response:
                total = int(response.headers.get("Content-Length") or 0)
                if total > MAX_DOWNLOAD_BYTES:
                    raise ValueError(tr("安装包大小超出限制"))
                received = 0
                with open(temp, "wb") as handle:
                    while not self._cancelled:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > MAX_DOWNLOAD_BYTES:
                            raise ValueError(tr("安装包大小超出限制"))
                        digest.update(chunk)
                        handle.write(chunk)
                        if total > 0:
                            self.progress.emit(min(100, int(received * 100 / total)))
            if self._cancelled:
                self._cleanup(temp)
                return
            if not hmac.compare_digest(digest.hexdigest(), self.expected_sha256):
                self._cleanup(temp)
                log_error("[更新] 安装包 SHA256 校验失败，已删除下载文件")
                self.failed.emit(tr("安装包校验失败"))
                return
            os.replace(temp, self.target)
            log_info(f"[更新] 下载完成：{self.target}")
            self.finished_ok.emit(self.target)
        except Exception as exc:
            self._cleanup(temp)
            log_error(f"[更新] 下载失败：{exc}")
            if is_cert_error(exc):
                self.failed.emit(tr("证书验证失败"))
            else:
                self.failed.emit(tr("下载失败").format(error=str(exc)))

    @staticmethod
    def _cleanup(path: str) -> None:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
