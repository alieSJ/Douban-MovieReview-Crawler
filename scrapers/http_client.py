"""HTTP 客户端：统一的浏览器头、礼貌限速、失败重试与指数退避。"""

from __future__ import annotations

import logging
import random
import time

import requests

log = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
}

RETRYABLE_STATUS = {500, 502, 503, 504}


class HttpClient:
    """带限速与重试的 requests.Session 封装。

    - 每次成功请求后按配置间隔休眠；
    - 连接错误和部分 5xx 自动重试并指数退避；
    - 4xx（含 403 和 429）立即交给调用方处理。
    """

    def __init__(
        self,
        headers: dict | None = None,
        cookies: str | None = None,
        min_delay: float = 1.0,
        max_delay: float = 2.5,
        max_retries: int = 3,
        timeout: int = 25,
        backoff_base: float = 2.0,
    ):
        self.session = requests.Session()
        self.session.headers.update({**DEFAULT_HEADERS, **(headers or {})})
        if cookies:
            self.session.headers["Cookie"] = cookies
        self.min_delay = max(min_delay, 0.0)
        self.max_delay = max(max_delay, self.min_delay)
        self.max_retries = max(max_retries, 1)
        self.timeout = timeout
        self.backoff_base = backoff_base

    def get(self, url: str, *, params=None, referer: str | None = None, **kwargs) -> requests.Response:
        headers = dict(kwargs.pop("headers", None) or {})
        if referer:
            headers["Referer"] = referer
        last_exc: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(
                    url, params=params, timeout=self.timeout,
                    headers=headers or None, **kwargs,
                )
            except requests.RequestException as exc:
                last_exc = exc
                log.warning("请求失败 (%d/%d) %s: %s", attempt, self.max_retries, url, exc)
            else:
                if resp.status_code == 200:
                    time.sleep(random.uniform(self.min_delay, self.max_delay))
                    return resp
                if resp.status_code in RETRYABLE_STATUS:
                    last_exc = requests.HTTPError(
                        f"HTTP {resp.status_code}", response=resp
                    )
                    log.warning(
                        "HTTP %s (%d/%d) %s", resp.status_code, attempt, self.max_retries, url
                    )
                else:
                    resp.raise_for_status()
                    return resp

            if attempt < self.max_retries:
                backoff = self.backoff_base ** attempt + random.uniform(0, 1)
                time.sleep(backoff)

        raise requests.RequestException(f"请求 {self.max_retries} 次后仍失败：{url}") from last_exc
