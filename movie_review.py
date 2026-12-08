"""豆瓣电影评论采集与分析，支持 IMDb 条目与公司作品列表。"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import requests

from scrapers.douban import (
    DOUBAN_COMMENT_FIELDS,
    DOUBAN_REVIEW_FIELDS,
    DOUBAN_REVIEW_SCALE,
    DoubanBlocked,
    DoubanLoginRequired,
    DoubanScraper,
)
from scrapers.http_client import HttpClient
from scrapers.imdb import (
    IMDB_REVIEW_FIELDS,
    IMDB_REVIEW_SCALE,
    IMDbBlocked,
    IMDbScraper,
    TITLE_TYPE_CODES,
)
from scrapers.utils import REVIEW_GROUPS, sample_review_groups, save_csv, save_json, save_text
from statistic import MovieReviewStatistic

log = logging.getLogger(__name__)
MASTER_FIELDS = [
    "imdb_id", "title", "original_title", "year", "imdb_type", "imdb_rating", "imdb_votes",
    "genres", "release_date", "runtime_seconds", "plot", "douban_id", "douban_title",
    "douban_rating", "douban_votes", "douban_match_status", "imdb_status", "douban_status",
]
REQUEST_ERRORS = (requests.RequestException, RuntimeError)


def number(value):
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("数量必须大于或等于 0")
    return parsed


def parse_review_groups(value):
    if value == "all":
        return REVIEW_GROUPS
    groups = tuple(dict.fromkeys(group.strip() for group in value.split(",")))
    if any(group not in REVIEW_GROUPS for group in groups):
        raise argparse.ArgumentTypeError("可选 all 或用逗号分隔的 " + ", ".join(REVIEW_GROUPS))
    return groups


def douban_id(value, kind):
    if re.fullmatch(r"[0-9]+", value):
        return value
    url = urlsplit(value)
    host = "movie.douban.com" if kind == "subject" else "www.douban.com"
    match = re.fullmatch(rf"/{kind}/([0-9]+)/?", url.path)
    if url.scheme in {"http", "https"} and url.netloc.lower() == host and match:
        return match.group(1)
    raise ValueError(f"无效的豆瓣{('条目' if kind == 'subject' else '片单')}链接或 ID")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", metavar="电影", nargs="*", help="豆瓣片名、条目 ID 或链接，可传多个")
    parser.add_argument("--doulist", help="豆瓣片单 ID 或链接")
    parser.add_argument("--source", choices=["imdb", "douban", "all"],
                        help="采集平台，指定 IMDb 输入时默认 all，其余默认 douban")
    parser.add_argument("--out", type=Path, default=Path("data"), help="输出目录，默认 ./data")
    parser.add_argument("--limit", type=number, default=30, help="每个平台最多处理的条目数，默认 30")
    parser.add_argument("--max-comments", type=number, default=100, help="每部最多采集的豆瓣短评数")
    parser.add_argument("--max-douban-reviews", type=number, default=10, help="每部最多采集的豆瓣长评数")
    parser.add_argument("--douban-review-groups", type=parse_review_groups, metavar="类别",
                        help="对豆瓣短评和长评按星级随机抽样，可选 all 或逗号分隔的 "
                             "positive（4–5 星）、neutral（3 星）、negative（1–2 星）、unrated（无评分）")
    parser.add_argument("--douban-review-pool", type=number, metavar="N",
                        help="豆瓣分组抽样时每部短评和长评各自最多读取的候选条数")
    parser.add_argument("--no-full-reviews", action="store_true", help="豆瓣长评只采集摘要")
    parser.add_argument("--skip-tv", action=argparse.BooleanOptionalAction, default=True,
                        help="豆瓣电视剧条目仅保存详情，默认开启")
    parser.add_argument("--douban-cookie", help="自己的豆瓣登录 Cookie，也可用环境变量 DOUBAN_COOKIE")
    parser.add_argument("--douban-cookie-file", type=Path, help="从文件读取一行豆瓣登录 Cookie")
    parser.add_argument("--imdb-id", action="append", default=[], help="IMDb 影片 ID，可重复指定")
    parser.add_argument("--company-id", help="IMDb 公司 ID")
    parser.add_argument("--company-name", help="IMDb 公司名称，用于反查或校验")
    parser.add_argument("--seed-tconst", help="用已知影片的 IMDb ID 反查公司 ID")
    parser.add_argument("--title-types", default="movie",
                        help="IMDb 公司列表的作品类型，逗号分隔，可选 " + ",".join(TITLE_TYPE_CODES))
    parser.add_argument("--sort", help="IMDb 公司列表排序，例如 num_votes,desc")
    parser.add_argument("--max-reviews", type=number, default=30, help="每部最多采集的 IMDb 评论数")
    parser.add_argument("--imdb-review-groups", "--review-groups", type=parse_review_groups, metavar="类别",
                        help="对 IMDb 评论按评分档随机抽样，可选 all 或逗号分隔的 "
                             "positive（8–10 分）、neutral（5–7 分）、negative（1–4 分）、unrated（无评分）")
    parser.add_argument("--imdb-review-pool", "--review-pool", type=number, metavar="N",
                        help="IMDb 分组抽样时每部最多读取的候选条数")
    parser.add_argument("--min-delay", type=float, default=1.0, help="IMDb 请求最小间隔（秒）")
    parser.add_argument("--max-delay", type=float, default=2.0, help="IMDb 请求最大间隔（秒）")
    parser.add_argument("--douban-min-delay", type=float, default=2.5, help="豆瓣请求最小间隔（秒）")
    parser.add_argument("--douban-max-delay", type=float, default=4.5, help="豆瓣请求最大间隔（秒）")
    parser.add_argument("--save-html", action="store_true", help="保存采集页面到输出目录的 raw 文件夹")
    parser.add_argument("--analyze", type=Path, help="离线分析已保存的短评 JSON")
    parser.add_argument("--font", type=Path, help="词云中文字体文件")
    parser.add_argument("--show", action="store_true", help="生成词云后打开预览")
    parser.add_argument("--no-analysis", action="store_true", help="采集时跳过统计和词云")
    args = parser.parse_intermixed_args(argv)

    imdb_input = bool(args.imdb_id or args.company_id or args.company_name or args.seed_tconst)
    if args.analyze is not None:
        if (imdb_input or args.targets or args.doulist or args.source or args.no_analysis
                or args.imdb_review_groups or args.imdb_review_pool is not None
                or args.douban_review_groups or args.douban_review_pool is not None):
            parser.error("--analyze 需要单独运行，可搭配 --out、--font 和 --show")
        return args
    if args.limit == 0:
        parser.error("--limit 必须大于 0")
    if args.company_id and not re.fullmatch(r"co[0-9]+", args.company_id):
        parser.error("--company-id 的格式为 co 加数字")
    if any(not re.fullmatch(r"tt[0-9]+", id_) for id_ in args.imdb_id):
        parser.error("--imdb-id 的格式为 tt 加数字")
    if args.seed_tconst and not re.fullmatch(r"tt[0-9]+", args.seed_tconst):
        parser.error("--seed-tconst 的格式为 tt 加数字")
    if not args.company_id and bool(args.company_name) != bool(args.seed_tconst):
        parser.error("反查公司时需同时提供 --company-name 和 --seed-tconst")

    args.source = args.source or ("all" if imdb_input else "douban")
    if args.source == "douban" and imdb_input:
        parser.error("使用 IMDb 输入时请选择 --source imdb 或 all")
    if args.source == "imdb" and (args.targets or args.doulist):
        parser.error("使用豆瓣输入时请选择 --source douban 或 all")
    if args.source in {"imdb", "all"} and not imdb_input:
        parser.error("IMDb 采集需要 --imdb-id、--company-id 或一组公司反查参数")
    for platform, groups, pool in (
        ("imdb", args.imdb_review_groups, args.imdb_review_pool),
        ("douban", args.douban_review_groups, args.douban_review_pool),
    ):
        if groups and args.source not in {platform, "all"}:
            parser.error(f"--{platform}-review-groups 需要 --source {platform} 或 all")
        if pool is not None and (not groups or pool == 0):
            parser.error(f"--{platform}-review-pool 必须与 --{platform}-review-groups 一起使用，且大于 0")

    try:
        if args.doulist:
            args.doulist = douban_id(args.doulist, "doulist")
    except ValueError as exc:
        parser.error(str(exc))
    delays = [(args.min_delay, args.max_delay), (args.douban_min_delay, args.douban_max_delay)]
    if any(not (0 <= low <= high and math.isfinite(high)) for low, high in delays):
        parser.error("请求间隔必须为有限的非负数，最小间隔不得大于最大间隔")
    return args


def get_cookie(args):
    if args.douban_cookie_file:
        cookie = args.douban_cookie_file.read_text(encoding="utf-8-sig").strip()
    else:
        cookie = args.douban_cookie or os.environ.get("DOUBAN_COOKIE", "")
    return cookie.removeprefix("Cookie:").strip() or None


def select_subject(douban, target):
    target = target.strip()
    if re.fullmatch(r"[0-9]+", target) or "://" in target:
        return douban_id(target, "subject")
    candidates = douban.search_subject(target)
    if not candidates:
        raise ValueError(f"未找到与「{target}」匹配的豆瓣条目")
    print(f"「{target}」的搜索结果")
    for index, candidate in enumerate(candidates, 1):
        year = f"（{candidate['year']}）" if candidate.get("year") else ""
        print(f"  {index}. {candidate.get('title') or '未命名'}{year}  ID {candidate['subject_id']}")
    while True:
        choice = input("请输入序号（回车跳过）：").strip()
        if not choice:
            return None
        if choice.isdecimal() and len(choice) <= len(str(len(candidates))):
            index = int(choice) - 1
            if 0 <= index < len(candidates):
                return candidates[index]["subject_id"]
        print("请输入列表里的序号。")


def raw_path(args, name):
    return args.out / "raw" / f"{name}.html" if args.save_html else None


def review_pool_limit(limit, groups, pool):
    return (pool or max(100, limit * 5)) if groups else limit


def select_reviews(reviews, groups, limit, scale, label):
    if not groups:
        return reviews, {}
    sampled = sample_review_groups(reviews, groups, limit, scale)
    log.info("%s 从 %d 条候选中抽样，%s", label, len(reviews),
             "，".join(f"{group} {len(items)} 条" for group, items in sampled.items()))
    return [review for items in sampled.values() for review in items], sampled


def save_reviews(directory, id_, reviews, groups):
    for group, items in groups.items():
        save_json(directory / group / f"{id_}.json", items)
    save_json(directory / f"{id_}.json", reviews)


def analyze_comments(args, title, comments, out):
    statistic = MovieReviewStatistic(title, comments, output_dir=out)
    save_json(out / "statistics.json", statistic.stastic_star())
    try:
        path = statistic.statistic_comment(font_path=args.font, show=args.show)
    except (OSError, ValueError, ImportError) as exc:
        log.warning("星级统计已保存，词云生成失败：%s", exc)
        return False
    if path:
        log.info("已保存词云 %s", path)
    else:
        log.info("%s 没有可用于词云的短评词语", title)
    return True


def run_imdb(args, rows, all_reviews):
    http = HttpClient(min_delay=args.min_delay, max_delay=args.max_delay)
    imdb = IMDbScraper(http)
    titles = {id_: {"imdb_id": id_} for id_ in args.imdb_id}
    failed = False
    company_id = args.company_id
    if company_id or args.company_name:
        try:
            if not company_id:
                company_id = imdb.resolve_company_id(args.company_name, args.seed_tconst)
                save_text(args.out / "imdb" / "company_id.txt", company_id)
            if args.company_name:
                name = imdb.get_company_name(company_id)
                if name and args.company_name.casefold() not in name.casefold():
                    log.warning("公司 %s 的 IMDb 名称为 %s，请核对指定的公司", company_id, name)
            types = [item.strip() for item in args.title_types.split(",") if item.strip()]
            company_titles = imdb.list_company_titles(
                company_id, title_types=types, max_titles=args.limit, sort=args.sort,
                save_html_dir=str(args.out) if args.save_html else None,
            )
            titles.update((item["imdb_id"], item) for item in company_titles)
        except IMDbBlocked as exc:
            log.error("IMDb 采集已停止：%s", exc)
            return False
        except REQUEST_ERRORS as exc:
            log.error("IMDb 公司作品列表获取失败：%s", exc)
            failed = True

    selected = list(titles.values())[:args.limit]
    save_json(args.out / "imdb" / "titles_all.json", selected)
    rows.extend({**item, "imdb_status": "pending"} for item in selected)
    for row in rows:
        id_ = row["imdb_id"]
        statuses = []
        try:
            details = imdb.get_title_details(id_)
            row.update({k: v for k, v in details.items() if k in MASTER_FIELDS and v is not None})
            save_json(args.out / "imdb" / "details" / f"{id_}.json", details)
        except IMDbBlocked as exc:
            row["imdb_status"] = "blocked"
            log.error("IMDb 采集已停止：%s", exc)
            return False
        except REQUEST_ERRORS as exc:
            statuses.append("details_failed")
            log.warning("IMDb %s 详情获取失败：%s", id_, exc)
        if args.max_reviews:
            try:
                reviews = imdb.get_reviews(
                    id_, max_reviews=review_pool_limit(args.max_reviews, args.imdb_review_groups, args.imdb_review_pool),
                    save_html_path=raw_path(args, f"imdb_reviews_{id_}"),
                )
                for review in reviews:
                    review["imdb_id"] = id_
                    review["url"] = f"https://www.imdb.com/title/{id_}/reviews/"
                reviews, groups = select_reviews(
                    reviews, args.imdb_review_groups, args.max_reviews, IMDB_REVIEW_SCALE, f"IMDb {id_}",
                )
                save_reviews(args.out / "imdb" / "reviews", id_, reviews, groups)
                all_reviews.extend(reviews)
            except IMDbBlocked as exc:
                row["imdb_status"] = "blocked"
                log.error("IMDb 采集已停止：%s", exc)
                return False
            except REQUEST_ERRORS as exc:
                statuses.append("reviews_failed")
                log.warning("IMDb %s 评论获取失败：%s", id_, exc)
        row["imdb_status"] = "|".join(statuses) or "ok"
        failed |= bool(statuses)
    return bool(selected) and not failed


def match_douban(args, douban, row, cache):
    titles = dict.fromkeys(filter(None, (row.get("original_title"), row.get("title"))))
    for title in titles:
        for candidate in douban.search_subject(title):
            sid = candidate["subject_id"]
            if sid not in cache:
                try:
                    cache[sid] = douban.get_subject(sid, raw_path(args, f"douban_subject_{sid}"))
                except requests.HTTPError as exc:
                    if exc.response is None or exc.response.status_code != 404:
                        raise
                    continue
            if cache[sid].get("imdb_id") == row["imdb_id"]:
                return sid
    return None


def collect_douban_subject(args, douban, sid, row, subject, all_comments, all_reviews):
    row["douban_status"] = "pending"
    try:
        if subject is None:
            subject = douban.get_subject(sid, raw_path(args, f"douban_subject_{sid}"))
    except DoubanBlocked:
        row["douban_status"] = "blocked"
        raise
    except REQUEST_ERRORS as exc:
        row["douban_status"] = "details_failed"
        log.warning("豆瓣条目 %s 的详情获取失败：%s", sid, exc)
        return False

    base = args.out / "douban"
    save_json(base / "subjects" / f"{sid}.json", subject)
    row.update(
        douban_title=subject.get("title") or row.get("douban_title"),
        douban_rating=subject.get("rating"), douban_votes=subject.get("votes"),
        title=row.get("title") or subject.get("title"),
        year=row.get("year") or subject.get("year"),
        imdb_id=row.get("imdb_id") or subject.get("imdb_id"),
    )
    if args.skip_tv and subject.get("is_tv"):
        row["douban_status"] = "skipped_tv"
        log.info("豆瓣条目 %s 是电视剧，已保存详情", sid)
        return True

    statuses = []
    douban_groups = args.douban_review_groups
    douban_pool = args.douban_review_pool
    if args.max_comments:
        try:
            comments = douban.get_short_comments(
                sid, max_comments=review_pool_limit(args.max_comments, douban_groups, douban_pool),
                save_html_path=raw_path(args, f"douban_comments_{sid}"),
            )
        except DoubanBlocked:
            row["douban_status"] = "comments_blocked"
            raise
        except DoubanLoginRequired as exc:
            statuses.append("comments_need_login")
            log.warning("%s", exc)
        except REQUEST_ERRORS as exc:
            statuses.append("comments_failed")
            log.warning("豆瓣条目 %s 的短评获取失败：%s", sid, exc)
        else:
            comments, groups = select_reviews(
                comments, douban_groups, args.max_comments, DOUBAN_REVIEW_SCALE, f"豆瓣 {sid} 短评",
            )
            save_reviews(base / "comments", sid, comments, groups)
            all_comments.extend(comments)
            if not args.no_analysis and not analyze_comments(
                args, row["douban_title"] or sid, comments, base / "analysis" / sid,
            ):
                statuses.append("wordcloud_failed")

    if args.max_douban_reviews:
        try:
            reviews = douban.get_reviews(
                sid, max_reviews=review_pool_limit(args.max_douban_reviews, douban_groups, douban_pool),
                fetch_full=not args.no_full_reviews and not douban_groups,
                save_html_path=raw_path(args, f"douban_reviews_{sid}"),
            )
            reviews, groups = select_reviews(
                reviews, douban_groups, args.max_douban_reviews, DOUBAN_REVIEW_SCALE, f"豆瓣 {sid} 长评",
            )
            if douban_groups and not args.no_full_reviews:
                douban.fetch_review_texts(reviews)
        except DoubanBlocked:
            row["douban_status"] = "|".join([*statuses, "reviews_blocked"])
            raise
        except DoubanLoginRequired as exc:
            statuses.append("reviews_need_login")
            log.warning("%s", exc)
        except REQUEST_ERRORS as exc:
            statuses.append("reviews_failed")
            log.warning("豆瓣条目 %s 的长评获取失败：%s", sid, exc)
        else:
            save_reviews(base / "reviews", sid, reviews, groups)
            all_reviews.extend(reviews)
            if not args.no_full_reviews and any(review["review_id"] and not review["full_text"] for review in reviews):
                statuses.append("review_text_incomplete")
    row["douban_status"] = "|".join(statuses) or "ok"
    return not statuses


def run_douban(args, rows, all_comments, all_reviews):
    douban = DoubanScraper(HttpClient(
        headers={"Accept-Language": "zh-CN,zh;q=0.9"}, cookies=get_cookie(args),
        min_delay=args.douban_min_delay, max_delay=args.douban_max_delay,
    ))
    targets = {}
    cache = {}
    failed = False
    imdb_rows = list(rows)

    names = args.targets
    if not names and not args.doulist and args.source == "douban":
        names = [input("请输入电影名称、豆瓣条目 ID 或链接：").strip()]
    for name in dict.fromkeys(filter(str.strip, names)):
        if len(targets) >= args.limit:
            break
        try:
            sid = select_subject(douban, name)
        except DoubanBlocked:
            raise
        except (ValueError, *REQUEST_ERRORS) as exc:
            log.warning("无法添加「%s」：%s", name, exc)
            failed = True
            continue
        if sid and sid not in targets:
            targets[sid] = {"douban_id": sid, "douban_match_status": "selected"}

    for row in imdb_rows:
        if len(targets) >= args.limit:
            break
        try:
            sid = match_douban(args, douban, row, cache)
        except DoubanBlocked:
            row["douban_match_status"] = "blocked"
            raise
        except REQUEST_ERRORS as exc:
            row["douban_match_status"] = "match_failed"
            log.warning("IMDb %s 匹配豆瓣失败：%s", row["imdb_id"], exc)
            failed = True
            continue
        if sid:
            row.update(douban_id=sid, douban_match_status="matched")
            targets[sid] = row
        else:
            row["douban_match_status"] = "no_match"
            failed = True

    if args.doulist and len(targets) < args.limit:
        try:
            items = douban.get_doulist(args.doulist, max_items=args.limit)
        except DoubanBlocked:
            raise
        except REQUEST_ERRORS as exc:
            log.warning("豆瓣片单 %s 获取失败：%s", args.doulist, exc)
            failed = True
        else:
            save_json(args.out / "douban" / f"doulist_{args.doulist}.json", items)
            failed |= not items
            for item in items:
                sid = item["douban_id"]
                targets.setdefault(sid, {
                    "douban_id": sid, "douban_title": item.get("title"), "year": item.get("year"),
                    "douban_match_status": "from_doulist",
                })
                if len(targets) >= args.limit:
                    break

    rows.extend(row for row in targets.values() if row["douban_match_status"] != "matched")
    for row in targets.values():
        row["douban_status"] = "pending"
    for sid, row in targets.items():
        ok = collect_douban_subject(args, douban, sid, row, cache.get(sid), all_comments, all_reviews)
        failed |= not ok
    if not targets:
        log.warning("没有选中的豆瓣条目。")
    return bool(targets) and not failed


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    if args.analyze:
        try:
            comments = json.loads(args.analyze.read_text(encoding="utf-8-sig"))
            if not isinstance(comments, list) or not all(isinstance(comment, dict) for comment in comments):
                raise ValueError("短评 JSON 应为对象数组")
            title = args.analyze.parent.name if args.analyze.stem == "comments" else args.analyze.stem
            return 0 if analyze_comments(args, title, comments, args.out / "analysis") else 1
        except (OSError, ValueError) as exc:
            log.error("离线分析失败：%s", exc)
            return 1

    rows, imdb_reviews, douban_comments, douban_reviews = [], [], [], []
    failed = False
    try:
        if args.source in {"imdb", "all"}:
            failed |= not run_imdb(args, rows, imdb_reviews)
        if args.source in {"douban", "all"}:
            try:
                failed |= not run_douban(args, rows, douban_comments, douban_reviews)
            except DoubanBlocked as exc:
                log.error("豆瓣采集已停止：%s", exc)
                failed = True

        if failed and not rows:
            log.error("采集失败，未获取任何条目，跳过汇总 CSV 写入。")
            return 1

        save_csv(args.out / "movies_master.csv", rows, MASTER_FIELDS)
        if args.source in {"imdb", "all"} and args.max_reviews:
            save_csv(args.out / "imdb_reviews_all.csv", imdb_reviews, IMDB_REVIEW_FIELDS)
        if args.source in {"douban", "all"}:
            if args.max_comments:
                save_csv(args.out / "douban_comments_all.csv", douban_comments, DOUBAN_COMMENT_FIELDS)
            if args.max_douban_reviews:
                save_csv(args.out / "douban_reviews_all.csv", douban_reviews, DOUBAN_REVIEW_FIELDS)
    except EOFError:
        log.error("需要选择条目，非交互运行可直接传入豆瓣条目 ID 或链接。")
        return 1
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        log.error("操作失败：%s", exc)
        return 1
    log.info("本次处理 %d 个条目，IMDb 评论 %d 条，豆瓣短评 %d 条，长评 %d 条。输出目录 %s",
             len(rows), len(imdb_reviews), len(douban_comments), len(douban_reviews), args.out.resolve())
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
