"""豆瓣爬虫：条目匹配、评分、星级分布、短评、长评、片单种子。

豆瓣反爬较严格，注意：
- 未登录时条目页可见，但短评/长评页大概率跳转登录页，能抓的评论很少；
- 频率过高会返回 403 或“检测到有异常请求”页面；
- 建议配置登录 Cookie（环境变量 DOUBAN_COOKIE 或 --douban-cookie），
  并把限速调低（默认 2.5~4.5 秒/请求）。

仅供个人学习研究，请控制频率、勿商用、自担账号风险。
"""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .utils import ReviewRatingScale, save_text

log = logging.getLogger(__name__)

BASE = "https://movie.douban.com"
WWW = "https://www.douban.com"

DOUBAN_COMMENT_FIELDS = [
    "douban_id", "cid", "author", "author_url", "rating", "rating_label",
    "time", "location", "votes", "content",
]
DOUBAN_REVIEW_FIELDS = [
    "douban_id", "review_id", "title", "author", "author_url", "rating",
    "date", "useful", "short", "full_text", "url",
]
DOUBAN_REVIEW_SCALE = ReviewRatingScale(maximum=5, neutral_min=3, positive_min=4)


class DoubanLoginRequired(RuntimeError):
    """页面要求登录（跳转到了 accounts.douban.com）。"""


class DoubanBlocked(RuntimeError):
    """豆瓣限流 / 403 / “异常请求”页面。"""


class DoubanScraper:
    def __init__(self, http):
        self.http = http

    # ==================================================================
    # 基础请求与反爬检测
    # ==================================================================
    def _get_page(self, url, params=None, referer: str | None = None, headers=None) -> str:
        try:
            kwargs = {"headers": headers} if headers else {}
            resp = self.http.get(url, params=params, referer=referer or (BASE + "/"), **kwargs)
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status == 401:
                raise DoubanLoginRequired(f"页面需要登录：{url}") from exc
            if status in (403, 429):
                raise DoubanBlocked(f"豆瓣返回 HTTP {status}：{url}") from exc
            raise

        text = resp.text
        final_url = urlsplit(resp.url or "")
        if final_url.hostname == "accounts.douban.com" or final_url.path.startswith("/passport"):
            raise DoubanLoginRequired(f"页面需要登录：{url}")
        if 'name="form_email"' in text or 'id="lz_form"' in text:
            raise DoubanLoginRequired(f"页面返回了登录表单（需要 Cookie）：{url}")
        if "有异常请求来自你的 IP" in text or "检测到有异常请求" in text:
            raise DoubanBlocked(
                f"豆瓣判定异常请求（IP 被限流），请降低频率或稍后再试：{url}"
            )
        if "<title>豆瓣</title>" in text and "载入中" in text and "<h1" not in text:
            raise DoubanBlocked(f"豆瓣返回了浏览器验证页：{url}")
        return text

    # ==================================================================
    # 搜索
    # ==================================================================
    def search_subject(self, query: str) -> list[dict]:
        """用豆瓣电影 suggest 接口按标题搜索条目（免登录可用，但偶发 403）。"""
        text = self._get_page(
            f"{BASE}/j/subject_suggest",
            params={"q": query},
            referer=BASE + "/",
            headers={"Accept": "application/json"},
        )
        if "异常请求" in text:
            raise DoubanBlocked(f"豆瓣 suggest 接口被限流：{query}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RuntimeError("豆瓣搜索返回了无法解析的响应，可使用条目 ID 或链接。") from exc
        out: list[dict] = []
        seen = set()
        for it in data if isinstance(data, list) else []:
            if not isinstance(it, dict):
                continue
            link = it.get("url") or it.get("sub_url")
            url = urlsplit(link if isinstance(link, str) else "")
            m = re.fullmatch(r"/subject/([0-9]+)/?", url.path)
            if url.hostname not in (None, "movie.douban.com") or it.get("type") not in (None, "", "movie", "tv"):
                continue
            sid = m.group(1) if m else str(it.get("id") or it.get("subject") or "")
            if not re.fullmatch(r"[0-9]+", sid) or sid in seen:
                continue
            seen.add(sid)
            out.append({
                "subject_id": sid,
                "title": it.get("title"),
                "year": it.get("year"),
                "type": it.get("type"),
                "rating": it.get("rating"),
            })
        return out

    # ==================================================================
    # 条目详情（评分、星级分布、IMDb 对应等）
    # ==================================================================
    def get_subject(self, sid: str, save_html_path: str | None = None) -> dict:
        url = f"{BASE}/subject/{sid}/"
        html = self._get_page(url)
        if save_html_path:
            save_text(save_html_path, html)
        subject = self.parse_subject(html, sid)
        if not subject["title"]:
            raise RuntimeError(f"无法解析豆瓣条目详情：{url}")
        return subject

    def parse_subject(self, html: str, sid: str) -> dict:
        """解析条目详情页 HTML（独立成函数便于离线测试）。"""
        soup = BeautifulSoup(html, "html.parser")
        out: dict = {"douban_id": sid, "douban_url": f"{BASE}/subject/{sid}/"}

        h1 = soup.select_one('h1 span[property="v:itemreviewed"]')
        title = soup.select_one('meta[property="og:title"]')
        out["title"] = h1.get_text(strip=True) if h1 else (title.get("content") if title else None)
        y = soup.select_one(".year")
        out["year"] = y.get_text(" ", strip=True).strip("()") if y else None

        rn = soup.select_one("strong.rating_num") or soup.select_one('[property="v:average"]')
        out["rating"] = rn.get_text(strip=True) if rn else None

        votes = None
        ve = soup.select_one('[property="v:votes"]')
        if ve:
            votes = ve.get_text(strip=True)
        else:
            m = re.search(r"([\d,]+)人评价", html)
            votes = m.group(1) if m else None
        vote_count = votes.replace(",", "") if votes else ""
        out["votes"] = int(vote_count) if vote_count.isdecimal() else None

        # 星级分布（5 星 → 1 星）
        dist = []
        for item in soup.select(".ratings-on-weight .item"):
            sp = item.select_one("[class*='star']")
            classes = " ".join(sp.get("class", [])) if sp else ""
            m = re.search(r"\b(?:allstar([1-5])0|stars?([1-5]))\b", classes)
            pct = item.select_one(".rating_per")
            if m:
                dist.append({
                    "stars": int(m.group(1) or m.group(2)),
                    "percent": pct.get_text(strip=True) if pct else None,
                })
        out["rating_distribution"] = dist

        info_el = soup.select_one("#info")
        info_text = info_el.get_text("\n", strip=True) if info_el else ""
        info: dict[str, str] = {}
        for line in info_text.splitlines():
            if ":" in line:
                k, _, val = line.partition(":")
                info[k.strip()] = val.strip()
        out["info"] = info
        out["types"] = [t.get_text(strip=True) for t in soup.select('[property="v:genre"]')]

        m = re.search(r"https?://www\.imdb\.com/title/(tt\d+)", html)
        if not m:
            # 兜底：部分页面只写纯文本 “IMDb: ttXXXXXXX”
            m = re.search(r"IMDb[:：]\s*(tt\d+)", html)
        out["imdb_id"] = m.group(1) if m else None

        m = re.search(r"(?:上映日期|首播)[：:]\s*([^\n<]+)", info_text)
        out["release"] = m.group(1).strip() if m else None
        # 电视剧特征：info 里有“首播/集数”
        out["is_tv"] = bool(re.search(r"首播|集数", info_text))

        cover = soup.select_one("#mainpic img") or soup.select_one("img[rel='v:image']")
        out["cover"] = cover.get("src") if cover else None
        return out

    # ==================================================================
    # 短评
    # ==================================================================
    def get_short_comments(
        self,
        sid: str,
        max_comments: int = 100,
        sort: str = "new_score",
        save_html_path: str | None = None,
    ) -> list[dict]:
        """抓取“看过的人的短评”。未登录通常只能抓到极少量（页面会跳登录）。"""
        comments: list[dict] = []
        seen = set()
        path = f"/subject/{sid}/comments"
        query = urlencode({"start": 0, "limit": 20, "status": "P", "sort": sort})
        url = f"{BASE}{path}?{query}"
        visited = set()
        while len(comments) < max_comments and url not in visited:
            try:
                html = self._get_page(url)
            except requests.HTTPError as exc:
                if not comments or exc.response is None or exc.response.status_code != 404:
                    raise
                log.info("豆瓣条目 %s 的后续短评页返回 404，保留已采集的 %d 条短评", sid, len(comments))
                break
            if save_html_path and not visited:
                save_text(save_html_path, html)
            visited.add(url)
            page_items = self.parse_comments(html, sid)
            if not page_items:
                log.info("短评页无内容，停止：%s", url)
                break
            previous_count = len(comments)
            for c in page_items:
                key = c["cid"] or (c["author"], c["time"], c["content"])
                if key in seen:
                    continue
                seen.add(key)
                comments.append(c)
                if len(comments) >= max_comments:
                    break
            if len(comments) == previous_count or len(comments) >= max_comments:
                break
            next_link = self._next_link(html)
            if not next_link:
                break
            next_page = urlsplit(urljoin(url, next_link))
            if f"{next_page.scheme}://{next_page.netloc}" != BASE or next_page.path.rstrip("/") != path:
                break
            url = next_page._replace(fragment="").geturl()
        return comments

    def parse_comments(self, html: str, sid: str) -> list[dict]:
        """解析短评页 HTML（独立成函数便于离线测试）。"""
        soup = BeautifulSoup(html, "html.parser")
        out: list[dict] = []
        for el in soup.select(".comment-item"):
            cid = el.get("data-cid") or ""
            author_url = ""
            author = ""
            a = el.select_one(".comment-info a[href*='douban.com/people']")
            if a:
                author = a.get_text(strip=True)
                author_url = a.get("href", "")
            rating = None
            rating_label = None
            rspan = el.select_one(".comment-info .rating") or el.select_one(
                ".comment-info [class*='allstar']"
            )
            if rspan:
                rating_label = rspan.get("title")
                m = re.search(r"allstar(\d)(\d)", " ".join(rspan.get("class", [])))
                if m:
                    rating = int(m.group(1))  # allstar50 -> 5 星
            time_el = el.select_one(".comment-time")
            time_text = ""
            if time_el:
                time_text = time_el.get("title") or time_el.get_text(strip=True)
            loc = el.select_one(".comment-location")
            votes = 0
            vc = el.select_one(".vote-count")
            if vc:
                m = re.search(r"[0-9]+", vc.get_text().replace(",", ""))
                votes = int(m.group(0)) if m else 0
            content_el = el.select_one(".short") or el.select_one("p span.short")
            content = content_el.get_text("\n", strip=True) if content_el else ""
            if not (author or content):
                continue
            out.append({
                "douban_id": sid,
                "cid": cid,
                "author": author,
                "author_url": author_url,
                "rating": rating,
                "rating_label": rating_label,
                "time": time_text,
                "location": loc.get_text(strip=True) if loc else None,
                "votes": votes,
                "content": content,
            })
        return out

    # ==================================================================
    # 长评（影评）
    # ==================================================================
    def get_reviews(
        self,
        sid: str,
        max_reviews: int = 10,
        fetch_full: bool = True,
        save_html_path: str | None = None,
    ) -> list[dict]:
        reviews: list[dict] = []
        seen = set()
        start = 0
        limit = 20
        while len(reviews) < max_reviews and start < 200:
            html = self._get_page(f"{BASE}/subject/{sid}/reviews", params={"start": start})
            if save_html_path and start == 0:
                save_text(save_html_path, html)
            page_items = self.parse_reviews(html, sid, fetch_full=False)
            if not page_items:
                log.info("长评第 %d 页无内容，停止（start=%d）", start // limit + 1, start)
                break
            previous_count = len(reviews)
            for r in page_items:
                key = r["review_id"] or (r["author"], r["date"], r["title"])
                if key in seen:
                    continue
                seen.add(key)
                reviews.append(r)
                if len(reviews) >= max_reviews:
                    break
            if fetch_full:
                fetch_full = self.fetch_review_texts(reviews[previous_count:])
            if len(reviews) == previous_count or (len(page_items) < limit and self._next_link(html) is None):
                break  # 最后一页
            start += limit
        return reviews

    def fetch_review_texts(self, reviews: list[dict]) -> bool:
        """为已有长评补充全文，遇到登录要求时保留后续评论摘要。"""
        for review in reviews:
            if not review["review_id"]:
                continue
            try:
                review["full_text"] = self._fetch_review_full(review["review_id"])
            except DoubanLoginRequired as exc:
                log.warning("长评全文需要登录，后续保留摘要：%s", exc)
                return False
        return True

    def parse_reviews(self, html: str, sid: str, fetch_full: bool = True) -> list[dict]:
        """解析长评列表页 HTML（独立成函数便于离线测试）。"""
        soup = BeautifulSoup(html, "html.parser")
        items = soup.select(".review-item") or soup.select(".review")
        out: list[dict] = []
        for el in items:
            text = el.get_text(" ", strip=True)
            link = el.select_one('a[href*="/review/"]')
            rid = ""
            title = ""
            rurl = ""
            if link:
                rurl = link.get("href", "")
                m = re.search(r"/review/(\d+)/?", rurl)
                rid = m.group(1) if m else ""
                title = link.get_text(strip=True)
            author = ""
            author_url = ""
            for a in el.select("a[href*='douban.com/people']"):
                t = a.get_text(strip=True)
                if t:
                    author, author_url = t, a.get("href", "")
                    break
            date = ""
            meta = el.select_one(".main-meta")
            if meta:
                date = meta.get_text(strip=True)
            else:
                m = re.search(r"\d{4}-\d{2}-\d{2}", text)
                date = m.group(0) if m else ""
            rating = None
            rspan = el.select_one("[class*='allstar']")
            if rspan:
                m = re.search(r"allstar(\d)(\d)", " ".join(rspan.get("class", [])))
                if m:
                    rating = int(m.group(1))
            useful = 0
            m = re.search(r"(\d+)\s*有用", text)
            if m:
                useful = int(m.group(1))
            short_el = el.select_one(".review-short")
            short = short_el.get_text("\n", strip=True) if short_el else ""
            full_text = None
            if fetch_full and rid:
                full_text = self._fetch_review_full(rid)
            if not (rid or title):
                continue
            out.append({
                "douban_id": sid,
                "review_id": rid,
                "title": title,
                "author": author,
                "author_url": author_url,
                "rating": rating,
                "date": date,
                "useful": useful,
                "short": short,
                "full_text": full_text,
                "url": f"{BASE}/review/{rid}/" if rid else rurl,
            })
        return out

    def _fetch_review_full(self, rid: str) -> str | None:
        """长评全文：豆瓣有 /j/review/{rid}/full 接口，返回 JSON 或 HTML 片段。"""
        url = f"{BASE}/j/review/{rid}/full"
        try:
            text = self._get_page(
                url, referer=f"{BASE}/review/{rid}/",
                headers={"Accept": "application/json"},
            )
        except (DoubanBlocked, DoubanLoginRequired):
            raise
        except requests.RequestException as exc:
            log.warning("长评全文获取失败 rid=%s: %s", rid, exc)
            return None
        text = text.strip()
        body = text if text.startswith("<") else None
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                body = data.get("body") or data.get("html")
        except json.JSONDecodeError:
            pass
        if not isinstance(body, str):
            return None
        soup = BeautifulSoup(body, "html.parser")
        content = soup.get_text("\n", strip=True)
        return content or None

    @staticmethod
    def _next_link(html: str) -> str | None:
        soup = BeautifulSoup(html, "html.parser")
        link = soup.select_one("a.next[href], .next a[href], a[rel=next][href]")
        return link["href"] if link else None

    # ==================================================================
    # 片单（doulist）种子
    # ==================================================================
    def get_doulist(self, doulist_id: int, max_items: int | None = None) -> list[dict]:
        """抓取指定豆瓣片单的电影条目。"""
        items: list[dict] = []
        seen: set[str] = set()
        start = 0
        total: int | None = None
        while True:
            html = self._get_page(
                f"{WWW}/doulist/{doulist_id}/",
                params={"start": start, "sort": "seq", "sub_type": ""},
                referer=WWW,
            )
            if total is None:
                m = re.search(r"全部\((\d+)\)", html)
                if m:
                    total = int(m.group(1))
                    log.info("片单共 %d 部", total)
            page_items = self.parse_doulist(html)
            if not page_items:
                break
            previous_count = len(items)
            for rec in page_items:
                if rec["douban_id"] and rec["douban_id"] not in seen:
                    seen.add(rec["douban_id"])
                    items.append(rec)
                    if max_items and len(items) >= max_items:
                        return items
            if len(items) == previous_count or (total is not None and start + 25 >= total):
                break
            start += 25
        return items

    def parse_doulist(self, html: str) -> list[dict]:
        """解析片单页 HTML（独立成函数便于离线测试）。"""
        soup = BeautifulSoup(html, "html.parser")
        blocks = soup.select(".doulist-item")
        out: list[dict] = []
        if not blocks:
            # 回退：全文正则提取条目链接
            for m in re.finditer(r"movie\.douban\.com/subject/(\d+)/", html):
                sid = m.group(1)
                out.append({"douban_id": sid, "title": None, "rating": None,
                            "votes": None, "year": None})
            return out
        for block in blocks:
            rec = {"douban_id": None, "title": None, "rating": None,
                   "votes": None, "year": None}
            for a in block.select("a[href*='movie.douban.com/subject/']"):
                m = re.search(r"/subject/(\d+)", a.get("href", ""))
                if m:
                    rec["douban_id"] = m.group(1)
                t = a.get_text(strip=True)
                if t and not rec["title"]:
                    rec["title"] = t
            text = block.get_text(" ", strip=True)
            m = re.search(r"([\d.]+)\s*\((\d+)人评价\)", text)
            if m:
                rec["rating"] = m.group(1)
                rec["votes"] = int(m.group(2))
            m = re.search(r"年份[:：]\s*(\d{4})", text)
            if m:
                rec["year"] = m.group(1)
            out.append(rec)
        return out
