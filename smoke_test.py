#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线冒烟测试：用伪造的页面片段验证解析逻辑（不需要联网）。

运行：python smoke_test.py
依赖：requests、beautifulsoup4（未安装时自动跳过相关用例）。
"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock


def test_utils() -> None:
    from scrapers.utils import deep_find, deep_find_all, extract_next_data, safe_filename

    nd = {"props": {"pageProps": {
        "searchResults": {"titleResults": {
            "titleListItems": [{"titleId": "tt2724064"}], "total": 1}},
        "pageData": {"reviews": [{"reviewId": "rw1"}], "paginationKey": "KEY1"},
    }}}
    html = (
        '<html><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(nd) + "</script></html>"
    )
    got = extract_next_data(html)
    assert got == nd, "extract_next_data 应还原 JSON"
    assert deep_find(got, "paginationKey") == "KEY1"
    assert list(deep_find_all(got, "titleListItems")) == [[{"titleId": "tt2724064"}]]
    assert deep_find(got, "不存在") is None
    assert safe_filename('a/b:c*?"<>|') == "a_b_c"
    print("[PASS] utils: __NEXT_DATA__ / deep_find / safe_filename")


def test_imdb() -> None:
    try:
        from scrapers.imdb import IMDbScraper
    except ImportError as exc:
        print(f"[SKIP] imdb（缺少依赖：{exc}，请先 pip install -r requirements.txt）")
        return

    item = {
        "titleId": "tt2724064",
        "titleText": {"text": "Sharknado"},
        "originalTitleText": {"text": "Sharknado"},
        "releaseYear": {"year": 2013},
        "titleType": {"id": "tvMovie", "text": "TV Movie"},
        "ratingsSummary": {"aggregateRating": 5.1, "voteCount": 32100},
        "primaryImage": {"url": "https://example.com/poster.jpg"},
        "plot": {"plotText": {"plainText": "A tornado full of sharks."}},
    }
    rec = IMDbScraper._normalize_search_item(item)
    assert rec["imdb_id"] == "tt2724064"
    assert rec["year"] == 2013 and rec["imdb_type"] == "tvMovie"
    assert rec["imdb_rating"] == 5.1 and rec["imdb_votes"] == 32100
    assert rec["plot"] == "A tornado full of sharks."
    assert IMDbScraper._normalize_search_item({"id": "nm0001"}) is None  # 非影片节点

    review_json = {
        "reviewId": "rw1",
        "author": {"displayName": "Bob"},
        "reviewRating": {"rating": 8},
        "date": "July 12, 2013",
        "reviewHeader": "So bad",
        "body": "Great chaos",
        "helpful": {"up": 23},
    }
    rv = IMDbScraper._normalize_review_json(review_json)
    assert rv["author"] == "Bob" and rv["rating"] == 8 and rv["helpful_votes"] == 23

    frag = """<article class="imdb-user-review" data-review-id="rw123456">
      <a class="title" href="/review/rw123456/">So bad it's good</a>
      <span class="review-date">July 12, 2013</span>
      <a class="display-name-link" href="/user/ur123/">Bob</a>
      <div class="rating-other-user-rating"><span>8</span><span>/10</span></div>
      <div class="text show-more__control">This movie is a masterpiece of chaos.</div>
      <div class="actions">23 out of 30 people found this helpful.</div>
    </article>"""
    parsed = IMDbScraper._parse_reviews_html(frag)
    assert parsed, "HTML 评论片段应解析出至少 1 条"
    p = parsed[0]
    assert p["author"] == "Bob" and p["rating"] == 8.0
    assert p["helpful_votes"] == 23 and "masterpiece" in p["body"]
    assert IMDbScraper._extract_next_key('<div data-key="KEY2"></div>') == "KEY2"
    assert IMDbScraper._extract_next_key('{"paginationKey":"KEY3"}') == "KEY3"
    print("[PASS] imdb: 列表项 / 评论 JSON / 评论 HTML / 翻页 key")


def test_imdb_review_groups() -> None:
    try:
        from scrapers.imdb import IMDB_REVIEW_SCALE, IMDbScraper
        from scrapers.utils import REVIEW_GROUPS, review_rating_group, sample_review_groups
    except ImportError as exc:
        print(f"[SKIP] imdb 评论分组（缺少依赖：{exc}）")
        return

    http = Mock()
    first = {"reviews": [
        {"reviewId": "rw1", "rating": 8, "body": "第一条评论"},
        {"reviewId": "rw1", "rating": 8, "body": "重复评论"},
    ]}
    http.get.side_effect = [
        SimpleNamespace(status_code=200, text=(
            f'<script id="__NEXT_DATA__">{json.dumps(first)}</script>'
            '<div data-key="NEXT"></div>'
        )),
        SimpleNamespace(status_code=200, text=(
            '<article class="imdb-user-review" data-review-id="rw2">'
            '<div class="rating-other-user-rating">4/10</div>'
            f'<div class="text">{"下一页的唯一评论。" * 20}</div></article>'
        )),
    ]
    reviews = IMDbScraper(http).get_reviews("tt2724064", max_reviews=2)
    assert [review["review_id"] for review in reviews] == ["rw1", "rw2"]

    assert [review_rating_group(value, IMDB_REVIEW_SCALE) for value in (1, 4, "5", 7, 8, 10, None, 11, True)] == [
        "negative", "negative", "neutral", "neutral", "positive", "positive", "unrated", "unrated", "unrated",
    ]
    reviews = [{"review_id": f"rw{index}", "rating": rating}
               for index, rating in enumerate([8, 9, 10, 10, 6, 7, 4, None, None])]
    sampled = sample_review_groups(reviews, REVIEW_GROUPS, 8, IMDB_REVIEW_SCALE)
    assert {group: len(items) for group, items in sampled.items()} == {
        "positive": 3, "neutral": 2, "negative": 1, "unrated": 2,
    }
    assert len({review["review_id"] for items in sampled.values() for review in items}) == 8
    selected = sample_review_groups(reviews, ("negative", "unrated"), 8, IMDB_REVIEW_SCALE)
    assert set(selected) == {"negative", "unrated"}
    assert selected["negative"] == [reviews[6]]
    assert {review["review_id"] for review in selected["unrated"]} == {"rw7", "rw8"}
    assert sample_review_groups([], ("negative",), 8, IMDB_REVIEW_SCALE) == {"negative": []}
    print("[PASS] imdb: 评论翻页去重 / 评分边界 / 分档抽样")


def test_douban() -> None:
    try:
        from scrapers.douban import DOUBAN_REVIEW_SCALE, DoubanBlocked, DoubanLoginRequired, DoubanScraper
        from scrapers.utils import REVIEW_GROUPS, review_rating_group, sample_review_groups
    except ImportError as exc:
        print(f"[SKIP] douban（缺少依赖：{exc}，请先 pip install -r requirements.txt）")
        return

    d = DoubanScraper(http=None)

    subj_html = """<html><head><title>鲨卷风 (豆瓣)</title></head><body>
    <h1><span property="v:itemreviewed">鲨卷风 Sharknado</span></h1>
    <span class="year">(2013)</span>
    <strong class="rating_num" property="v:average">3.9</strong>
    <span property="v:votes">6623</span>
    <div class="ratings-on-weight">
      <div class="item"><span class="allstar50"></span><span class="rating_per">55.0%</span></div>
      <div class="item"><span class="allstar40"></span><span class="rating_per">30.0%</span></div>
    </div>
    <div id="info">导演: 安东尼·C·费兰特<br/>类型: 喜剧 / 科幻<br/>
    制片国家/地区: 美国<br/>上映日期: 2013-07-11(美国)<br/>
    IMDb: <a href="https://www.imdb.com/title/tt2724064/" target="_blank" rel="nofollow">tt2724064</a></div>
    </body></html>"""
    subj = d.parse_subject(subj_html, "21772770")
    assert subj["title"].startswith("鲨卷风"), subj["title"]
    assert subj["year"] == "2013"
    assert subj["rating"] == "3.9" and subj["votes"] == 6623
    assert subj["rating_distribution"][0]["stars"] == 5
    assert subj["imdb_id"] == "tt2724064"
    assert subj["is_tv"] is False
    assert subj["release"].startswith("2013-07-11")

    comments_html = """<html><body>
    <div class="comment-item" data-cid="1000001"><div class="comment"><h3>
      <span class="comment-vote"><span class="vote-count">12</span></span>
      <span class="comment-info"><a href="https://www.douban.com/people/abc/">某人</a>
      <span class="allstar40 rating" title="推荐"></span>
      <span class="comment-time" title="2013-07-12 10:00:00">2013-07-12</span>
      <span class="comment-location">上海</span></span></h3>
      <p><span class="short">很好看的鲨鱼风暴。</span></p></div></div>
    </body></html>"""
    cs = d.parse_comments(comments_html, "21772770")
    assert cs, "短评应解析出至少 1 条"
    c = cs[0]
    assert c["cid"] == "1000001" and c["author"] == "某人" and c["rating"] == 4
    assert c["rating_label"] == "推荐" and c["location"] == "上海" and c["votes"] == 12
    assert c["content"] == "很好看的鲨鱼风暴。" and c["time"] == "2013-07-12 10:00:00"

    reviews_html = """<html><body>
    <div class="review-item"><h2><a href="https://movie.douban.com/review/5550001/">年度神作</a></h2>
    <div class="review-hd-info"><a href="https://www.douban.com/people/x/">影评人</a>
    <span class="main-meta">2013-07-13</span></div>
    <span class="allstar30"></span>
    <p class="review-short">关于这部山寨电影的完整吐槽……12有用</p></div>
    </body></html>"""
    rs = d.parse_reviews(reviews_html, "21772770", fetch_full=False)
    assert rs, "长评应解析出至少 1 条"
    r = rs[0]
    assert r["review_id"] == "5550001" and r["title"] == "年度神作"
    assert r["author"] == "影评人" and r["date"] == "2013-07-13"
    assert r["rating"] == 3 and r["useful"] == 12
    assert r["url"] == "https://movie.douban.com/review/5550001/"

    assert [review_rating_group(value, DOUBAN_REVIEW_SCALE) for value in (1, 2, 3, 4, 5, None, 6)] == [
        "negative", "negative", "neutral", "positive", "positive", "unrated", "unrated",
    ]
    assert sample_review_groups([c, r], REVIEW_GROUPS, 4, DOUBAN_REVIEW_SCALE) == {
        "positive": [c], "neutral": [r], "negative": [], "unrated": [],
    }
    d._fetch_review_full = Mock(side_effect=["长评全文", DoubanLoginRequired("需要登录")])
    extra_reviews = [{"review_id": "5550002", "full_text": None}, {"review_id": "5550003", "full_text": None}]
    assert not d.fetch_review_texts([r, *extra_reviews])
    assert r["full_text"] == "长评全文" and all(review["full_text"] is None for review in extra_reviews)
    assert [call.args[0] for call in d._fetch_review_full.call_args_list] == ["5550001", "5550002"]

    doulist_html = """<html><body><div class="doulist-item">
      <a href="https://movie.douban.com/subject/21772770/"><img src="x.jpg"/></a>
      <a href="https://movie.douban.com/subject/21772770/">鲨卷风 Sharknado</a>
      3.9 (6623人评价) 年份: 2013
    </div></body></html>"""
    dl = d.parse_doulist(doulist_html)
    assert dl and dl[0]["douban_id"] == "21772770" and dl[0]["rating"] == "3.9"
    assert dl[0]["votes"] == 6623 and dl[0]["year"] == "2013"

    http = Mock()
    search_url = "https://movie.douban.com/j/subject_suggest"
    http.get.return_value = SimpleNamespace(url=search_url, text=json.dumps([
        {"url": "https://movie.douban.com/subject/1292052/", "type": "movie", "title": "肖申克的救赎"},
        {"id": "1295644", "type": "movie", "title": "这个杀手不太冷"},
        {"sub_url": "https://movie.douban.com/subject/1292052/"},
        {"url": "https://book.douban.com/subject/123/"},
    ]))
    candidates = DoubanScraper(http).search_subject("片名")
    assert [candidate["subject_id"] for candidate in candidates] == ["1292052", "1295644"]

    http.get.return_value = SimpleNamespace(
        url=search_url, text="<html><title>豆瓣</title><div>载入中 ...</div></html>"
    )
    try:
        DoubanScraper(http).search_subject("片名")
    except DoubanBlocked:
        pass
    else:
        raise AssertionError("浏览器验证页应停止豆瓣采集")
    print("[PASS] douban: 搜索 / 条目 / 短评 / 长评 / 片单 / 浏览器验证页")


def test_douban_comments_pagination() -> None:
    try:
        from requests import HTTPError, Response
        from scrapers.douban import DoubanScraper
    except ImportError as exc:
        print(f"[SKIP] douban 短评分页（缺少依赖：{exc}）")
        return

    url = "https://movie.douban.com/subject/24753810/comments"
    first_url = f"{url}?start=0&limit=20&status=P&sort=new_score"
    next_query = "?start=380&limit=20&status=P&sort=new_score"
    next_url = url + next_query
    first = SimpleNamespace(url=first_url, text=(
        '<div class="comment-item" data-cid="1"><span class="short">短评</span></div>'
        f'<div id="paginator"><a class="next" href="{next_query.replace("&", "&amp;")}">后页</a></div>'
    ))
    last = SimpleNamespace(url=next_url, text="".join(
        f'<div class="comment-item" data-cid="{cid}"><span class="short">短评</span></div>'
        for cid in range(2, 22)
    ))
    http = Mock()
    d = DoubanScraper(http)
    http.get.side_effect = [first, last]
    assert len(d.get_short_comments("24753810", max_comments=500)) == 21
    assert [call.args[0] for call in http.get.call_args_list] == [first_url, next_url]

    response = Response()
    response.status_code = 404
    error = HTTPError(response=response)
    http.get.side_effect = [first, error]
    assert [c["cid"] for c in d.get_short_comments("24753810")] == ["1"]

    http.get.side_effect = error
    try:
        d.get_short_comments("24753810")
    except HTTPError as exc:
        assert exc.response.status_code == 404
    else:
        raise AssertionError("短评首页返回 404 应报告失败")
    print("[PASS] douban: 短评分页 / 末页满 20 条 / 后续页与首页 404")


if __name__ == "__main__":
    failures = 0
    for fn in (test_utils, test_imdb, test_imdb_review_groups, test_douban, test_douban_comments_pagination):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"[FAIL] {fn.__name__}: {type(exc).__name__}: {exc}")
    sys.exit(1 if failures else 0)
