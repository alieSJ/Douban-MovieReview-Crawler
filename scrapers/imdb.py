"""IMDb 爬虫：公司作品列表、影片评分详情、用户评论。

页面说明：
- IMDb 新版页面把数据嵌在 <script id="__NEXT_DATA__"> 的 JSON 中，本模块
  优先深度查找 JSON 字段（对小幅改版更健壮），失败时回退到 HTML 解析；
- 评分来自作品列表 / 详情页的 ratingsSummary，评论来自
  /title/{tconst}/reviews/ 页面及其 _ajax 翻页接口。

仅供个人学习研究。IMDb 服务条款禁止自动化抓取，请务必控制频率、勿商用。
"""

from __future__ import annotations

import logging
import re
from urllib.parse import quote, urlencode

import requests
from bs4 import BeautifulSoup

from .utils import ReviewRatingScale, deep_find, deep_find_all, extract_next_data, save_text

log = logging.getLogger(__name__)

BASE = "https://www.imdb.com"

# CLI 用名 -> IMDb title_type 参数代码
TITLE_TYPE_CODES = {
    "movie": "feature",
    "tv_movie": "tv_movie",
    "video": "video",
    "tv_series": "tv_series",
    "tv_mini_series": "tv_mini_series",
    "short": "short",
    "tv_special": "tv_special",
    "video_game": "video_game",
}

IMDB_REVIEW_FIELDS = [
    "imdb_id", "review_id", "author", "rating", "date", "title",
    "body", "helpful_votes", "spoiler", "url",
]
IMDB_REVIEW_SCALE = ReviewRatingScale(maximum=10, neutral_min=5, positive_min=8)


class IMDbBlocked(RuntimeError):
    """IMDb 反爬拦截（常见表现：HTTP 202 空响应 / 403 / 429）。"""


class IMDbScraper:
    def __init__(self, http):
        self.http = http

    # ------------------------------------------------------------------
    # 基础请求
    # ------------------------------------------------------------------
    def _get(self, url, **kwargs) -> requests.Response:
        try:
            resp = self.http.get(url, **kwargs)
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (403, 429):
                raise IMDbBlocked(f"IMDb 返回 HTTP {status}") from exc
            raise
        self._check_block(resp)
        return resp

    @staticmethod
    def _check_block(resp: requests.Response) -> None:
        # 本项目开发时观察到 IMDb 对部分爬虫请求返回 HTTP 202 + 空内容
        if resp.status_code == 202:
            raise IMDbBlocked(f"IMDb 返回 HTTP {resp.status_code}，无法读取影片页面。")

    # ------------------------------------------------------------------
    # 公司 ID 解析
    # ------------------------------------------------------------------
    def resolve_company_id(self, company_name: str, seed_tconst: str) -> str:
        """通过一部已知作品的 Company credits 页面反查公司 ID。

        返回形如 coXXXXXXX 的 ID。
        """
        url = f"{BASE}/title/{seed_tconst}/companycredits/"
        log.info("正在通过 %s 反查公司 ID（公司名: %s）……", url, company_name)
        resp = self._get(url, referer=BASE + "/")
        html = resp.text
        target = company_name.lower().strip()

        candidates: list[tuple[str, str]] = []

        # 1) __NEXT_DATA__ JSON 里找 {"id": "coXXXX", "name": "..."} 一类的节点
        nd = extract_next_data(html)
        if isinstance(nd, dict):
            stack = [nd]
            while stack:
                node = stack.pop()
                if isinstance(node, dict):
                    cid = node.get("id")
                    name = node.get("name") or node.get("displayName") or ""
                    if isinstance(cid, str) and re.fullmatch(r"co\d+", cid) and name:
                        candidates.append((cid, str(name)))
                    stack.extend(node.values())
                elif isinstance(node, list):
                    stack.extend(node)

        # 2) HTML 锚点兜底：<a href="/company/coXXXXXXX/">公司名</a>
        for m in re.finditer(r'href="/company/(co\d+)/?"[^>]*>([^<]+)<', html):
            candidates.append((m.group(1), m.group(2).strip()))

        for cid, name in candidates:
            if target in name.lower():
                log.info("命中公司：%s（%s）", name, cid)
                return cid
        raise RuntimeError(
            f"在种子影片 {seed_tconst} 的公司致谢页中找不到 {company_name!r}。"
            "请手动打开 Company credits 页查找公司 ID 后用 --company-id 指定。"
        )

    def get_company_name(self, company_id: str) -> str | None:
        """访问公司页，返回公司名（用于校验 ID 是否正确）。"""
        resp = self._get(f"{BASE}/company/{company_id}/", referer=BASE + "/")
        m = re.search(r"<title>(.*?)</title>", resp.text, re.DOTALL | re.IGNORECASE)
        if not m:
            return None
        return m.group(1).replace(" - IMDb", "").strip()

    # ------------------------------------------------------------------
    # 公司作品列表
    # ------------------------------------------------------------------
    def list_company_titles(
        self,
        company_id: str,
        title_types=("movie",),
        max_titles: int | None = None,
        sort: str | None = None,
        save_html_dir: str | None = None,
    ) -> list[dict]:
        """用 IMDb 高级搜索按公司列出作品（含列表页自带的评分）。"""
        codes = [TITLE_TYPE_CODES.get(t.strip(), t.strip()) for t in title_types]
        params = {
            "companies": company_id,
            "title_type": ",".join(codes),
            "count": "250",
        }
        if sort:
            params["sort"] = sort

        titles: list[dict] = []
        seen: set[str] = set()
        page = 1
        while True:
            url = f"{BASE}/search/title/?{urlencode({**params, 'page': str(page)})}"
            log.info("IMDb 作品列表第 %d 页：%s", page, url)
            resp = self._get(url, referer=f"{BASE}/search/title/")
            if save_html_dir and page == 1:
                save_text(f"{save_html_dir}/raw/imdb_search_page1.html", resp.text)

            items: list = []
            nd = extract_next_data(resp.text)
            if isinstance(nd, dict):
                for lst in deep_find_all(nd, "titleListItems"):
                    if isinstance(lst, list) and lst:
                        items = lst
                        break
            if not items:
                items = self._parse_search_html(resp.text)
                if items:
                    log.info("第 %d 页走 HTML 回退解析，得到 %d 条", page, len(items))
            if not items:
                break

            added = 0
            for it in items:
                rec = self._normalize_search_item(it)
                if not rec or rec["imdb_id"] in seen:
                    continue
                seen.add(rec["imdb_id"])
                titles.append(rec)
                added += 1
                if max_titles and len(titles) >= max_titles:
                    return titles
            if added == 0:
                break  # 本页全是重复，说明已到末尾
            page += 1
        return titles

    @staticmethod
    def _normalize_search_item(it) -> dict | None:
        if not isinstance(it, dict):
            return None
        tconst = it.get("titleId") or it.get("id") or ""
        if not re.fullmatch(r"tt\d+", str(tconst)):
            return None

        def plain(v):
            if isinstance(v, dict):
                return v.get("text") or v.get("plainText") or ""
            return v

        title = plain(it.get("titleText")) or plain(it.get("originalTitleText")) or ""
        original = plain(it.get("originalTitleText")) or title
        year = it.get("releaseYear")
        if isinstance(year, dict):
            year = year.get("year")
        tt = it.get("titleType")
        ttype = tt.get("id") if isinstance(tt, dict) else tt

        rating = votes = None
        rs = it.get("ratingsSummary")
        if isinstance(rs, dict):
            rating = rs.get("aggregateRating")
            votes = rs.get("voteCount")

        img = it.get("primaryImage")
        plot = it.get("plot")
        plot_text = None
        if isinstance(plot, dict):
            pt = plot.get("plotText")
            plot_text = pt.get("plainText") if isinstance(pt, dict) else pt
        elif isinstance(plot, str):
            plot_text = plot

        return {
            "imdb_id": tconst,
            "title": title,
            "original_title": original,
            "year": year,
            "imdb_type": ttype,
            "imdb_rating": rating,
            "imdb_votes": votes,
            "poster": img.get("url") if isinstance(img, dict) else None,
            "plot": plot_text,
        }

    @staticmethod
    def _parse_search_html(html: str) -> list[dict]:
        """搜索页 __NEXT_DATA__ 解析失败时的 HTML 回退（新旧两版布局）。"""
        soup = BeautifulSoup(html, "html.parser")
        out: list[dict] = []
        # 新版布局
        for el in soup.select("li.ipc-metadata-list-summary-item"):
            a = el.select_one("a[href*='/title/tt']")
            if not a:
                continue
            m = re.search(r"/title/(tt\d+)", a.get("href", ""))
            if not m:
                continue
            text = el.get_text(" ", strip=True)
            rating = votes = None
            rm = re.search(r"(\d\.\d)\s*\(([\d.,KM]+)\)", text)
            if rm:
                rating = float(rm.group(1))
                votes = rm.group(2)
            out.append({
                "imdb_id": m.group(1),
                "title": a.get_text(strip=True),
                "original_title": a.get_text(strip=True),
                "year": None, "imdb_type": None,
                "imdb_rating": rating, "imdb_votes": votes,
                "poster": None, "plot": None,
            })
        # 旧版布局
        for el in soup.select(".lister-item"):
            a = el.select_one("h3 a[href*='/title/tt']")
            if not a:
                continue
            m = re.search(r"/title/(tt\d+)", a.get("href", ""))
            if not m:
                continue
            year = None
            ym = re.search(r"\((\d{4})[^)]*\)", el.select_one("h3").get_text())
            if ym:
                year = int(ym.group(1))
            rating = None
            rel = el.select_one(".ratings-imdb-rating")
            if rel:
                rm = re.search(r"(\d\.\d)", rel.get_text())
                rating = float(rm.group(1)) if rm else None
            out.append({
                "imdb_id": m.group(1),
                "title": a.get_text(strip=True),
                "original_title": a.get_text(strip=True),
                "year": year, "imdb_type": None,
                "imdb_rating": rating, "imdb_votes": None,
                "poster": None, "plot": None,
            })
        return out

    # ------------------------------------------------------------------
    # 影片详情（评分、类型、片长等）
    # ------------------------------------------------------------------
    def get_title_details(self, tconst: str) -> dict:
        resp = self._get(f"{BASE}/title/{tconst}/", referer=BASE + "/")
        out: dict = {"imdb_id": tconst}
        nd = extract_next_data(resp.text)
        if isinstance(nd, dict):
            overview = deep_find(nd, "aboveTheFoldData") or deep_find(nd, "mainColumnData") or nd
            for field, key, subkey in (
                ("title", "titleText", "text"),
                ("original_title", "originalTitleText", "text"),
                ("year", "releaseYear", "year"),
                ("imdb_type", "titleType", "id"),
            ):
                data = deep_find(overview, key)
                if isinstance(data, dict):
                    out[field] = data.get(subkey)
            out["imdb_rating"] = deep_find(nd, "aggregateRating")
            out["imdb_votes"] = deep_find(nd, "voteCount")
            genres = deep_find(nd, "genres")
            out["genres"] = genres if isinstance(genres, list) else None
            rd = deep_find(nd, "releaseDate")
            if isinstance(rd, dict):
                out["release_date"] = "-".join(
                    str(x) for x in (rd.get("year"), rd.get("month"), rd.get("day")) if x
                )
            rt = deep_find(nd, "runtime")
            out["runtime_seconds"] = rt.get("seconds") if isinstance(rt, dict) else rt
            plot = deep_find(nd, "plot")
            if isinstance(plot, dict):
                pt = plot.get("plotText")
                out["plot"] = pt.get("plainText") if isinstance(pt, dict) else pt
            else:
                out["plot"] = plot
        else:
            # HTML 回退
            m = re.search(
                r'<span itemprop="ratingValue">([\d.]+)</span>', resp.text
            )
            if m:
                out["imdb_rating"] = float(m.group(1))
            m = re.search(r'itemprop="ratingCount">([\d,]+)<', resp.text)
            if m:
                out["imdb_votes"] = int(m.group(1).replace(",", ""))
        if not out.get("title"):
            soup = BeautifulSoup(resp.text, "html.parser")
            title = soup.select_one('[data-testid="hero__pageTitle"]')
            if title:
                out["title"] = title.get_text(" ", strip=True)
            elif soup.title:
                text = soup.title.get_text(" ", strip=True).removesuffix(" - IMDb")
                match = re.fullmatch(r"(.+?)\s*\([^()]*?(\d{4})[^()]*?\)", text)
                if match:
                    out["title"], out["year"] = match.groups()
        return out

    # ------------------------------------------------------------------
    # 用户评论
    # ------------------------------------------------------------------
    def get_reviews(
        self,
        tconst: str,
        max_reviews: int = 50,
        sort: str = "helpfulnessScore",
        direction: str = "desc",
        save_html_path: str | None = None,
    ) -> list[dict]:
        """抓取影片的用户评论。

        第一页来自 /title/{tconst}/reviews/ 的 __NEXT_DATA__；
        后续页通过 /reviews/_ajax?paginationKey=... 翻页（接口下线时自动停止）。
        """
        reviews: list[dict] = []
        url = f"{BASE}/title/{tconst}/reviews/"
        resp = self._get(
            url,
            params={"sort": sort, "dir": direction},
            referer=f"{BASE}/title/{tconst}/",
        )
        if save_html_path:
            save_text(save_html_path, resp.text)

        key = None
        nd = extract_next_data(resp.text)
        if isinstance(nd, dict):
            for lst in deep_find_all(nd, "reviews"):
                if isinstance(lst, list) and lst:
                    for r in lst:
                        rv = self._normalize_review_json(r)
                        if rv:
                            reviews.append(rv)
                    break
            key = deep_find(nd, "paginationKey")
        if not reviews:
            reviews = self._parse_reviews_html(resp.text)
        key = key or self._extract_next_key(resp.text)

        # 按唯一评论数翻页，避免重复项挤占采集数量。
        unique_reviews: dict[str, dict] = {}
        seen_keys = set()
        while True:
            for review in reviews:
                review_key = review["review_id"] or f"{review['author']}-{review['date']}-{review['title']}"
                unique_reviews.setdefault(review_key, review)
            if not key or key in seen_keys or len(unique_reviews) >= max_reviews:
                break
            seen_keys.add(key)
            ajax_url = f"{BASE}/title/{tconst}/reviews/_ajax?paginationKey={quote(key)}"
            log.info("IMDb 评论翻页（已抓 %d 条）", len(unique_reviews))
            try:
                resp2 = self._get(ajax_url, referer=url)
            except requests.HTTPError as exc:
                if exc.response is None or exc.response.status_code not in (404, 410):
                    raise
                log.warning("评论翻页中止：%s", exc)
                break
            frag = resp2.text
            if len(frag) < 200:
                break
            reviews = self._parse_reviews_html(frag)
            key = self._extract_next_key(frag)

        return list(unique_reviews.values())[:max_reviews]

    @staticmethod
    def _normalize_review_json(r) -> dict | None:
        if not isinstance(r, dict):
            return None
        author = r.get("author")
        if isinstance(author, dict):
            author = (
                author.get("displayName")
                or author.get("name")
                or author.get("username")
                or ""
            )
        rid = r.get("reviewId") or r.get("id") or ""

        rating = r.get("reviewRating")
        if isinstance(rating, dict):
            rating = rating.get("rating") or rating.get("value")
        if rating is None:
            rating = r.get("rating") or r.get("userRating") or r.get("authorRating")

        date = (
            r.get("date")
            or r.get("creationDate")
            or r.get("creationTime")
            or r.get("createdDate")
            or ""
        )
        helpful = r.get("helpful")
        if isinstance(helpful, dict):
            helpful = helpful.get("up") or helpful.get("count") or 0
        if helpful is None:
            helpful = r.get("helpfulVotes") or 0

        title = r.get("reviewHeader") or r.get("title") or r.get("summary") or ""
        body = r.get("body") or r.get("reviewBody") or r.get("text") or ""
        spoiler = r.get("spoiler") or r.get("isSpoiler") or False

        if not (str(body).strip() or str(title).strip()):
            return None
        return {
            "review_id": rid,
            "author": str(author or "").strip(),
            "rating": rating,
            "date": date,
            "title": str(title).strip(),
            "body": str(body).strip(),
            "helpful_votes": helpful,
            "spoiler": bool(spoiler),
            "source": "json",
        }

    @staticmethod
    def _parse_reviews_html(fragment: str) -> list[dict]:
        """解析评论页 HTML（用于 _ajax 翻页片段或 __NEXT_DATA__ 缺失时的回退）。"""
        soup = BeautifulSoup(fragment, "html.parser")
        arts = (
            soup.select("article.imdb-user-review")
            or soup.select("article")
            or soup.select(".lister-item")
        )
        out: list[dict] = []
        for el in arts:
            rid = el.get("data-review-id") or ""
            if not rid:
                a = el.select_one("a[href*='/review/rw']")
                m = re.search(r"/review/(rw\d+)", a.get("href", "")) if a else None
                rid = m.group(1) if m else ""

            rating = None
            rel = el.select_one(".rating-other-user-rating") or el.select_one(
                "[class*='rating-other-user-rating']"
            )
            if rel:
                rm = re.search(r"(\d+(?:\.\d+)?)", rel.get_text())
                rating = float(rm.group(1)) if rm else None

            date = ""
            de = el.select_one(".review-date") or el.select_one("[class*='review-date']")
            if de:
                date = de.get_text(strip=True)

            author = ""
            ue = el.select_one(".display-name-link") or el.select_one(
                ".review-user"
            ) or el.select_one("[class*='display-name-link']")
            if ue:
                author = ue.get_text(strip=True)

            title = ""
            te = el.select_one("a.title") or el.select_one(".review-title")
            if te:
                title = te.get_text(strip=True)

            body = ""
            be = (
                el.select_one(".text.show-more__control")
                or el.select_one(".text")
                or el.select_one("[class*='show-more__control']")
            )
            if be:
                body = be.get_text("\n", strip=True)

            helpful = 0
            hm = re.search(
                r"([\d,]+)(?:\s+out of\s+[\d,]+)?\s+(?:person|people)\s+found this helpful",
                el.get_text(" ", strip=True),
            )
            if hm:
                helpful = int(hm.group(1).replace(",", ""))

            if not (rid or body or title):
                continue
            out.append({
                "review_id": rid,
                "author": author,
                "rating": rating,
                "date": date,
                "title": title,
                "body": body,
                "helpful_votes": helpful,
                "spoiler": False,
                "source": "html",
            })
        return out

    @staticmethod
    def _extract_next_key(fragment: str) -> str | None:
        m = re.search(r'data-key="([^"]+)"', fragment)
        if m:
            return m.group(1)
        m = re.search(r'"paginationKey"\s*:\s*"([^"]+)"', fragment)
        return m.group(1) if m else None
