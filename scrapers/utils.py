"""通用工具：__NEXT_DATA__ 解析、JSON 深度查找、文件存储。"""

from __future__ import annotations

import csv
from contextlib import contextmanager
import json
import logging
import random
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import NamedTuple

log = logging.getLogger(__name__)

# IMDb 新版页面把页面数据嵌在 <script id="__NEXT_DATA__"> 的 JSON 里
NEXT_DATA_RE = re.compile(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)
REVIEW_GROUPS = ("positive", "neutral", "negative", "unrated")


class ReviewRatingScale(NamedTuple):
    maximum: int
    neutral_min: int
    positive_min: int


def review_rating_group(value, scale: ReviewRatingScale) -> str:
    if isinstance(value, bool):
        return "unrated"
    try:
        rating = float(value)
    except (TypeError, ValueError, OverflowError):
        return "unrated"
    if not 1 <= rating <= scale.maximum:
        return "unrated"
    if rating >= scale.positive_min:
        return "positive"
    if rating >= scale.neutral_min:
        return "neutral"
    return "negative"


def sample_review_groups(reviews, groups, max_reviews: int, scale: ReviewRatingScale) -> dict[str, list[dict]]:
    """每轮从尚有候选的评分档各抽一条，直到达到上限。"""
    candidates = {group: [] for group in groups}
    for review in reviews:
        group = review_rating_group(review.get("rating"), scale)
        if group in candidates:
            candidates[group].append(review)

    sampled = {group: [] for group in candidates}
    active = [group for group, items in candidates.items() if items]
    random.shuffle(active)
    for group in active:
        random.shuffle(candidates[group])

    remaining = max_reviews
    while active and remaining > 0:
        for group in active[:remaining]:
            sampled[group].append(candidates[group].pop())
            remaining -= 1
        active = [group for group in active if candidates[group]]
    return sampled


def extract_next_data(html: str):
    """从页面 HTML 中提取 __NEXT_DATA__ JSON；失败返回 None。"""
    m = NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        log.warning("__NEXT_DATA__ JSON 解析失败: %s", exc)
        return None


def deep_find(obj, key):
    """深度优先查找 JSON 结构中第一个指定 key 的值；找不到返回 None。"""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = deep_find(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = deep_find(v, key)
            if r is not None:
                return r
    return None


def deep_find_all(obj, key):
    """返回 JSON 结构中所有指定 key 的值（生成器）。"""
    if isinstance(obj, dict):
        if key in obj:
            yield obj[key]
        for v in obj.values():
            yield from deep_find_all(v, key)
    elif isinstance(obj, list):
        for v in obj:
            yield from deep_find_all(v, key)


def ensure_dir(path) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


@contextmanager
def output_file(path, encoding="utf-8", newline=None):
    path = Path(path)
    ensure_dir(path.parent)
    tmp = NamedTemporaryFile(mode="w", encoding=encoding, newline=newline, dir=path.parent, delete=False)
    temp_path = Path(tmp.name)
    try:
        with tmp:
            yield tmp
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def save_json(path, data) -> None:
    with output_file(path) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    log.info("已保存 %s", path)


def save_text(path, text: str) -> None:
    ensure_dir(Path(path).parent)
    Path(path).write_text(text, encoding="utf-8")
    log.info("已保存 %s", path)


def save_csv(path, rows, fieldnames) -> None:
    """保存 CSV。使用 utf-8-sig 编码，Excel 直接双击打开不乱码。"""
    with output_file(path, encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    log.info("已保存 %s（%d 行）", path, len(rows))


def safe_filename(name: str, maxlen: int = 80) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name)).strip(" ._")
    return name[:maxlen] or "untitled"
