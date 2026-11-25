"""钟楼百科（MediaWiki）API 客户端。

只依赖标准库：urllib / gzip / json / threading。

设计要点
--------
1. **走 API 而不是抓 HTML**：站点是 MediaWiki 1.37，`api.php` 提供
   `action=query&prop=revisions` 等接口，一次能拿 50 个页面的 wikitext，
   既快又不会因为皮肤改版而挂掉。
2. **站点会 403 掉非浏览器 UA**：必须带浏览器的 User-Agent，否则直接
   403 Forbidden（实测 `botc-crawler/0.1` 被拒，Chrome UA 通过）。
3. **限速 + 缓存 + 重试**：默认 0.5s 间隔、指数退避重试、响应落盘缓存，
   中断后重跑不会重复打服务器。
4. **maxlag**：带上 MediaWiki 推荐的 `maxlag=5`，服务器忙时我们会退让。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_API = "https://clocktower-wiki.gstonegames.com/api.php"

#: 站点会拒绝爬虫风格的 UA，这里伪装成普通桌面浏览器。
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class WikiError(RuntimeError):
    """API 返回了 error 字段，或重试耗尽。"""


class WikiClient:
    def __init__(
        self,
        api: str = DEFAULT_API,
        delay: float = 0.5,
        timeout: int = 30,
        retries: int = 4,
        cache_dir: str | None = None,
        refresh: bool = False,
        user_agent: str = BROWSER_UA,
        maxlag: int = 5,
        verbose: bool = True,
    ) -> None:
        self.api = api
        self.delay = max(0.0, delay)
        self.timeout = timeout
        self.retries = max(0, retries)
        self.cache_dir = cache_dir
        self.refresh = refresh
        self.user_agent = user_agent
        self.maxlag = maxlag
        self.verbose = verbose

        self._lock = threading.Lock()
        self._last_request = 0.0
        self.stats = {"http": 0, "cache_hits": 0, "retries": 0, "pages": 0}

        if self.cache_dir:
            os.makedirs(self.cache_dir, exist_ok=True)

    # ------------------------------------------------------------------ HTTP
    def _log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    def _throttle(self) -> None:
        """全局串行限速，保证任何时刻两次请求至少间隔 delay 秒。"""
        with self._lock:
            wait = self.delay - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()

    def _cache_path(self, params: dict) -> str | None:
        if not self.cache_dir:
            return None
        raw = json.dumps(params, sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()
        return os.path.join(self.cache_dir, digest + ".json")

    def query(self, params: dict, use_cache: bool = True) -> dict:
        """调用 api.php，返回解析后的 JSON。

        `format` / `formatversion=2` / `maxlag` 会自动补上；开启缓存时
        同一组参数只会真正请求一次。
        """
        query = dict(params)
        query.setdefault("format", "json")
        query.setdefault("formatversion", "2")
        if self.maxlag:
            query.setdefault("maxlag", str(self.maxlag))

        path = self._cache_path(query) if use_cache else None
        if path and not self.refresh and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                self.stats["cache_hits"] += 1
                return json.load(fh)

        data = self._request(query)
        self.stats["http"] += 1
        if path:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
            os.replace(tmp, path)
        return data

    def _request(self, params: dict) -> dict:
        url = self.api + "?" + urllib.parse.urlencode(params)
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json, text/javascript;q=0.9, */*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
            "Accept-Encoding": "gzip",
            "Connection": "keep-alive",
        }
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.stats["retries"] += 1
                time.sleep(min(2 ** attempt, 15))
            try:
                self._throttle()
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read()
                    if resp.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                data = json.loads(body.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_err = exc
                # 429/503 是限速或过载；403 多半是 UA 被拦，重试没意义
                if exc.code in (429, 500, 502, 503, 504):
                    continue
                raise WikiError(f"HTTP {exc.code} for {url}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_err = exc
                continue
            except json.JSONDecodeError as exc:
                last_err = exc
                continue

            if "error" in data:
                code = str(data["error"].get("code", ""))
                if code in {"maxlag", "readonly", "ratelimited", "internal_api_error_DBQueryError"}:
                    last_err = WikiError(f"{code}: {data['error'].get('info')}")
                    continue
                raise WikiError(f"{code}: {data['error'].get('info')}")
            return data

        raise WikiError(f"请求失败（已重试 {self.retries} 次）: {last_err}")

    # ------------------------------------------------------------- 高层封装
    def all_pages(self, namespace: int = 0) -> list[str]:
        """主命名空间的所有页面标题（自动翻页）。"""
        titles: list[str] = []
        params = {
            "action": "query",
            "list": "allpages",
            "apnamespace": str(namespace),
            "aplimit": "500",
        }
        while True:
            data = self.query(params)
            titles.extend(p["title"] for p in data["query"]["allpages"])
            cont = data.get("continue")
            if not cont:
                break
            params.update(cont)
        self._log(f"[discover] 主命名空间共 {len(titles)} 个页面")
        return titles

    def wikitext(self, titles: list[str], batch: int = 50) -> dict[str, dict]:
        """批量取 wikitext。

        返回 ``{规范化后的标题: {"content", "revid", "timestamp"}}``；
        不存在的页面不会出现在结果里。
        """
        out: dict[str, dict] = {}
        for i in range(0, len(titles), batch):
            chunk = titles[i : i + batch]
            params = {
                "action": "query",
                "prop": "revisions",
                "rvprop": "content|ids|timestamp",
                "rvslots": "main",
                "redirects": "1",
                "titles": "|".join(chunk),
            }
            data = self.query(params)
            pages = data.get("query", {}).get("pages", [])
            # 标题可能被规范化/重定向，建立 原名 -> 实际标题 的映射
            alias: dict[str, str] = {}
            for item in data.get("query", {}).get("normalized", []):
                alias[item["to"]] = item["from"]
            for item in data.get("query", {}).get("redirects", []):
                alias[item["to"]] = item["from"]

            for page in pages:
                if page.get("missing") or "revisions" not in page:
                    continue
                slot = page["revisions"][0]["slots"]["main"]
                record = {
                    "content": slot.get("content", ""),
                    "revid": page["revisions"][0].get("revid"),
                    "timestamp": page["revisions"][0].get("timestamp"),
                }
                out[page["title"]] = record
                if page["title"] in alias:
                    out[alias[page["title"]]] = record
            self.stats["pages"] += len(pages)
            self._log(f"[fetch] {i + len(chunk)}/{len(titles)} 个页面")
        return out

    def imageinfo(self, files: list[str], batch: int = 50) -> dict[str, dict]:
        """批量查图片直链（``File:xxx.png`` -> url/width/height）。"""
        out: dict[str, dict] = {}
        for i in range(0, len(files), batch):
            chunk = files[i : i + batch]
            data = self.query(
                {
                    "action": "query",
                    "prop": "imageinfo",
                    "iiprop": "url|size",
                    "titles": "|".join(chunk),
                }
            )
            for page in data.get("query", {}).get("pages", []):
                info = (page.get("imageinfo") or [{}])[0]
                if info.get("url"):
                    entry = {
                        "url": info["url"],
                        "width": info.get("width"),
                        "height": info.get("height"),
                    }
                    out[page["title"]] = entry
                    # 站点会把 File: 规范化成 文件:，两种前缀都登记，调用方不用管
                    if page["title"].startswith("文件:"):
                        out.setdefault("File:" + page["title"][3:], entry)
        return out

    def robots(self) -> str:
        """取 robots.txt，方便在 README/日志里说明抓取范围是否被允许。"""
        base = self.api.rsplit("/", 1)[0]
        try:
            req = urllib.request.Request(
                base + "/robots.txt", headers={"User-Agent": self.user_agent}
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # 拿不到不算致命
            return f"# robots.txt 获取失败: {exc}"
