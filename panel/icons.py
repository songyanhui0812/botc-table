"""角色图标：从 data/images/ 找图，压成小尺寸后内嵌成 data URI。

面板是单文件 HTML，所以图标必须内联。原始头像平均 164 KB、8 个玩家就要 1.3 MB；
缩到 96px 的 PNG 只要十几 KB，一局下来 ≈ 200 KB，仍然可以双击直接打开。

有 Pillow 就缩放（可选依赖，只影响构建面板这一步），没有就原样内嵌。
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import urllib.parse
import urllib.request

DEFAULT_IMAGES = "data/images"
DEFAULT_SIZE = 96
DEFAULT_ICON_SIZE = DEFAULT_SIZE
EXTS = (".png", ".jpg", ".jpeg", ".webp")


def find_icon(role: str, images_dir: str = DEFAULT_IMAGES) -> str | None:
    """角色名 -> 图片路径。

    爬虫把图片存成 ``urllib.parse.quote(角色名) + 扩展名``，这里按同样的规则找，
    顺便容忍未编码的文件名（Windows 上手动放过图的情况）。
    """
    if not role:
        return None
    for candidate in (urllib.parse.quote(role, safe=""), role):
        base = os.path.join(images_dir, candidate)
        for ext in EXTS:
            path = base + ext
            if os.path.exists(path):
                return path
    return None


def resize_png_bytes(raw: bytes, size: int = DEFAULT_SIZE) -> bytes:
    """把图片缩到 ``size`` 内并转成 PNG；没有 Pillow 或失败就原样返回。"""
    try:
        from PIL import Image  # 可选依赖，只用于构建
    except ImportError:
        return raw
    try:
        image = Image.open(io.BytesIO(raw))
        image = image.convert("RGBA")
        image.thumbnail((size, size), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        payload = buffer.getvalue()
        return payload if len(payload) < len(raw) else raw
    except Exception:
        return raw


def to_data_uri(path: str, size: int = DEFAULT_SIZE) -> str:
    with open(path, "rb") as fh:
        raw = fh.read()
    return "data:image/png;base64," + base64.b64encode(resize_png_bytes(raw, size)).decode("ascii")


def write_thumbnail(raw: bytes, out_path: str, size: int = DEFAULT_SIZE) -> bool:
    """把图片缩放后落盘成缩略图文件，返回是否成功。"""
    try:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "wb") as fh:
            fh.write(resize_png_bytes(raw, size))
        return True
    except OSError:
        return False


def icon_for(role: str, images_dir: str = DEFAULT_IMAGES, size: int = DEFAULT_SIZE) -> str | None:
    path = find_icon(role, images_dir)
    return to_data_uri(path, size) if path else None


# --------------------------------------------------------------- 远端头像
#: 自制角色没有本地图，剧本 JSON 里给的是各路图床的 URL；只抓 Top N，其余首字兜底
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _cache_path(url: str, cache_dir: str) -> str:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    ext = os.path.splitext(url.split("?")[0])[1].lower()
    if ext not in EXTS:
        ext = ".png"
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, digest + ext)


def fetch_icon_bytes(url: str, cache_dir: str = "data/scripts/icons", timeout: int = 10) -> bytes | None:
    """下载（带缓存）返回原始字节；失败返回 None。"""
    if not url or not url.startswith("http"):
        return None
    path = _cache_path(url, cache_dir)
    if not (os.path.exists(path) and os.path.getsize(path) > 500):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Referer": "https://www.bilibili.com/",
                    "Accept": "image/avif,image/webp,image/png,image/*,*/*;q=0.8",
                },
            )
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                data = resp.read()
            if len(data) < 500:  # 图床偶尔回一张错误占位图
                return None
            with open(path + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(path + ".tmp", path)
        except Exception:
            return None
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def icon_from_url(url: str, cache_dir: str = "data/scripts/icons", size: int = DEFAULT_SIZE, timeout: int = 10) -> str | None:
    """下载（带缓存）并缩成 data URI；失败返回 None，调用方继续用首字兜底。"""
    raw = fetch_icon_bytes(url, cache_dir=cache_dir, timeout=timeout)
    if not raw:
        return None
    return "data:image/png;base64," + base64.b64encode(resize_png_bytes(raw, size)).decode("ascii")
