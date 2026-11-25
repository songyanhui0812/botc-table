"""B 站接口客户端：buvid 引导、wbi 签名、限速、退避、磁盘缓存。

为什么要这么麻烦
----------------
* 空间投稿列表接口带风控，签名（wbi）不对就返回 -352；
* 连续请求几张会 -509「请求过于频繁」，需要 1.5s 以上的间隔和指数退避；
* 图文/专栏正文接口不需要登录，但要带 buvid3 cookie 才稳。

这个模块只做「把请求变成字典」，解析放在 parse.py，编排放在 crawl.py。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

#: wbi 混入表（B 站前端固定顺序）
MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61,
    26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36,
    20, 34, 44, 52,
]

RETRY_CODES = {-352, -509, -412, -500, 429}


class BiliError(RuntimeError):
    pass


class BiliClient:
    def __init__(
        self,
        delay: float = 1.6,
        timeout: int = 25,
        retries: int = 6,
        cache_dir: str | None = ".cache_bili",
        refresh: bool = False,
        verbose: bool = True,
    ) -> None:
        self.delay = delay
        self.timeout = timeout
        self.retries = retries
        self.cache_dir = cache_dir
        self.refresh = refresh
        self.verbose = verbose
        self.cookie = ""
        self._mixin = ""
        self._last = 0.0
        self.stats = {"http": 0, "cache": 0, "retry": 0, "error": 0}
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)

    # ------------------------------------------------------------- 基础请求
    def _log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    def _throttle(self) -> None:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def _get(self, url: str, referer: str = "https://www.bilibili.com/") -> str:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": BROWSER_UA,
                "Referer": referer,
                "Accept": "application/json, text/plain, */*",
                "Cookie": self.cookie,
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", "replace")

    def _cache_path(self, key: str) -> str | None:
        if not self.cache_dir:
            return None
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
        return os.path.join(self.cache_dir, digest + ".json")

    # --------------------------------------------------------------- 引导
    def bootstrap(self) -> None:
        if self.cookie and self._mixin:
            return
        spi = json.loads(self._get("https://api.bilibili.com/x/frontend/finger/spi"))
        if spi.get("code") != 0:
            raise BiliError(f"拿 buvid 失败: {spi}")
        self.cookie = f"buvid3={spi['data']['b_3']}; buvid4={spi['data']['b_4']}"
        nav = json.loads(self._get("https://api.bilibili.com/x/web-interface/nav"))
        wbi = (nav.get("data") or {}).get("wbi_img") or {}
        if not wbi.get("img_url"):
            raise BiliError("拿 wbi key 失败，可能是风控页")
        img = wbi["img_url"].rsplit("/", 1)[-1].split(".")[0]
        sub = wbi["sub_url"].rsplit("/", 1)[-1].split(".")[0]
        self._mixin = "".join((img + sub)[i] for i in MIXIN_TAB)[:32]
        self._log("[bili] cookie + wbi key 就绪")

    def sign(self, params: dict) -> str:
        self.bootstrap()
        query = dict(params)
        query["wts"] = int(time.time())
        clean = {k: re.sub(r"[!'()*]", "", str(v)) for k, v in sorted(query.items())}
        base = urllib.parse.urlencode(clean)
        query["w_rid"] = hashlib.md5((base + self._mixin).encode("utf-8")).hexdigest()
        return urllib.parse.urlencode(query)

    # --------------------------------------------------------------- 调用
    def api(self, path: str, params: dict | None = None, *, wbi: bool = False, referer: str = "", cache_tag: str = "") -> dict:
        """返回 ``data`` 字段；``code != 0`` 时抛错（可重试的错误已内部重试）。"""
        params = dict(params or {})
        self.bootstrap()
        query = self.sign(params) if wbi else urllib.parse.urlencode(params)
        url = f"https://api.bilibili.com{path}?{query}"
        cache_key = cache_tag or url
        cache_path = self._cache_path(cache_key)
        if cache_path and not self.refresh and os.path.exists(cache_path):
            self.stats["cache"] += 1
            with open(cache_path, "r", encoding="utf-8") as fh:
                return json.load(fh)

        last: Exception | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.stats["retry"] += 1
                time.sleep(min(2 ** attempt, 30))
            try:
                self._throttle()
                body = self._get(url, referer or "https://www.bilibili.com/")
                payload = json.loads(body)
                self.stats["http"] += 1
                code = payload.get("code")
                if code in RETRY_CODES:
                    last = BiliError(f"{code} {payload.get('message')}")
                    continue
                if code != 0:
                    self.stats["error"] += 1
                    raise BiliError(f"{code} {payload.get('message')} ({path})")
                data = payload.get("data")
                if cache_path:
                    with open(cache_path + ".tmp", "w", encoding="utf-8") as fh:
                        json.dump(data, fh, ensure_ascii=False)
                    os.replace(cache_path + ".tmp", cache_path)
                return data
            except urllib.error.HTTPError as exc:
                last = exc
                self.stats["error"] += 1
                if exc.code in (429, 500, 502, 503, 504):
                    continue
                raise BiliError(f"HTTP {exc.code} {path}") from exc
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last = exc
                self.stats["error"] += 1
                continue
        raise BiliError(f"重试 {self.retries} 次仍失败: {last}")

    # ------------------------------------------------------------ 业务封装
    def space_articles(self, mid: int, pn: int = 1, ps: int = 20) -> dict:
        return self.api(
            "/x/space/article",
            {"mid": mid, "pn": pn, "ps": ps, "sort": "publish_time"},
            referer=f"https://space.bilibili.com/{mid}/article",
        )

    def article_view(self, cv: int) -> dict:
        return self.api(
            "/x/article/view",
            {"id": cv},
            referer=f"https://www.bilibili.com/read/cv{cv}/",
        )

    # --------------------------------------------------- 页面兜底（API 被风控时）
    STUB_MAX = 20000  # 风控页只有 3KB 左右，正常页 30KB+

    def article_page(self, cv: int) -> dict | None:
        """直接抓专栏 HTML 里的 ``__INITIAL_STATE__.detail.modules``。

        `/x/article/view` 会被 -352/-509 卡住，但网页是另一个限流桶；
        风控时会返回 3KB 的空壳，所以按体积判断并重试。
        """
        url = f"https://www.bilibili.com/read/cv{cv}/"
        for attempt in range(4):
            try:
                self._throttle()
                body = self._get(url)
            except Exception:
                body = ""
            if len(body) > self.STUB_MAX:
                match = re.search(r"__INITIAL_STATE__\s*=\s*(\{.*?\});", body, re.S)
                if match:
                    try:
                        detail = (json.loads(match.group(1)).get("detail") or {})
                    except json.JSONDecodeError:
                        detail = {}
                    if detail.get("modules"):
                        return self._modules_to_article(detail)
            time.sleep(4 * (attempt + 1))
        return None

    @staticmethod
    def _modules_to_article(detail: dict) -> dict:
        """把 opus 的 modules 结构折成和 article/view 一致的字段。"""
        mods = {m.get("module_type"): m for m in detail.get("modules") or []}
        title = ((mods.get("MODULE_TYPE_TITLE") or {}).get("module_title") or {}).get("text", "")
        author = ((mods.get("MODULE_TYPE_AUTHOR") or {}).get("module_author") or {})
        paragraphs = (((mods.get("MODULE_TYPE_CONTENT") or {}).get("module_content") or {}).get("paragraphs") or [])

        parts: list[str] = []
        images: list[str] = []
        for para in paragraphs:
            if para.get("text"):
                words = []
                for node in para["text"].get("nodes") or []:
                    if node.get("type") == "TEXT_NODE_TYPE_WORD":
                        words.append((node.get("word") or {}).get("words", ""))
                    elif node.get("type") == "TEXT_NODE_TYPE_RICH":
                        rich = node.get("rich") or {}
                        if rich.get("type") == "RICH_TEXT_NODE_TYPE_IMAGE":
                            url = (rich.get("pic") or {}).get("url")
                            if url:
                                images.append(url)
                                parts.append(f'<img src="{url}">')
                        else:
                            words.append(rich.get("text", ""))
                parts.append("<p>" + "".join(words) + "</p>")
            if para.get("list"):
                for item in para["list"].get("items") or []:
                    words = [
                        (n.get("word") or {}).get("words", "")
                        for n in item.get("nodes") or []
                        if n.get("type") == "TEXT_NODE_TYPE_WORD"
                    ]
                    parts.append("<p>· " + "".join(words) + "</p>")
            if para.get("pic"):
                for pic in para["pic"].get("pics") or []:
                    url = pic.get("url")
                    if url:
                        images.append(url)
                        parts.append(f'<img src="{url}">')

        return {
            "id": detail.get("id_str"),
            "title": title,
            "content": "\n".join(parts),
            "image_urls": images,
            "publish_time": author.get("pub_ts"),
            "summary": "",
        }

    def opus_detail(self, opus_id: str) -> dict:
        return self.api(
            "/x/polymer/web-dynamic/v1/opus/detail",
            {"id": opus_id, "timezone_offset": -480},
            referer="https://www.bilibili.com/",
        )

    def download(self, url: str, dest: str) -> bool:
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            return True
        try:
            self._throttle()
            req = urllib.request.Request(
                url,
                headers={"User-Agent": BROWSER_UA, "Referer": "https://www.bilibili.com/"},
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            with open(dest + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(dest + ".tmp", dest)
            return True
        except Exception:
            return False
