"""豆瓣短评分析，兼容旧版与当前的短评 JSON 字段。"""

from functools import lru_cache
from pathlib import Path
import re
import shutil
import subprocess

STOPWORDS = Path(__file__).resolve().parent / "data" / "stopwords.txt"


def as_int(value):
    try:
        return int(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return 0


@lru_cache(maxsize=1)
def chinese_font():
    paths = [
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simsun.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Medium.ttc"),
    ]
    if shutil.which("fc-list"):
        result = subprocess.run(
            ["fc-list", ":lang=zh-cn", "-f", "%{file}\n"],
            capture_output=True,
            text=True,
            check=False,
        )
        paths.extend(Path(line) for line in result.stdout.splitlines() if line)
    return next((path for path in paths if path.is_file()), None)


class MovieReviewStatistic:
    def __init__(self, movie_name, comments_dict, *, output_dir=None):
        self.movie_name = movie_name
        self.comments_dict = comments_dict
        safe_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(movie_name)).strip(" .")
        self.output_dir = Path(output_dir) if output_dir is not None else Path("data") / (
            safe_name or "untitled"
        )
        self.stars_count = dict.fromkeys(range(1, 6), 0)

    def stastic_star(self):
        """保留原项目调用方法，返回统计并打印到终端。"""
        self.stars_count = dict.fromkeys(range(1, 6), 0)
        total_votes = 0
        weighted_total = 0
        for comment in self.comments_dict:
            stars = as_int(comment.get("rating", comment.get("stars")))
            votes = max(0, as_int(comment.get("votes", comment.get("upvote"))))
            if stars in self.stars_count:
                self.stars_count[stars] += 1
                total_votes += votes
                weighted_total += stars * votes

        weighted = weighted_total / total_votes if total_votes else None
        print(f"{self.movie_name}（{len(self.comments_dict)} 条短评）")
        for star, count in self.stars_count.items():
            print(f"  {star} 星 {count} 条")
        if weighted is None:
            print("  点赞加权平均星级 无可加权的评分")
        else:
            print(f"  点赞加权平均星级 {weighted:.2f}")
        return {
            "comments": len(self.comments_dict),
            "stars_count": self.stars_count,
            "unrated": len(self.comments_dict) - sum(self.stars_count.values()),
            "weighted_average": weighted,
        }

    def statistic_comment(self, *, font_path=None, show=False):
        """生成中文词云并返回文件路径。没有可用文本时返回 None。"""
        texts = [
            comment["content"].strip() for comment in self.comments_dict
            if isinstance(comment.get("content"), str) and comment["content"].strip()
        ]
        if not texts:
            return None

        import jieba.analyse
        from wordcloud import WordCloud

        stopwords = set(STOPWORDS.read_text(encoding="utf-8").splitlines())
        keywords = [
            word for text in texts for word in jieba.analyse.extract_tags(text, topK=20)
            if word not in stopwords and any(char.isalpha() for char in word)
        ]
        if not keywords:
            return None
        font = Path(font_path).expanduser() if font_path else chinese_font()
        if font is None or not font.is_file():
            raise ValueError("找不到中文字体，请通过 --font 指定字体文件。")

        cloud = WordCloud(
            background_color="white", width=1000, height=800,
            font_path=str(font), max_words=200, collocations=False, stopwords=set(),
        ).generate(" ".join(keywords))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        path = self.output_dir / "wordcloud.png"
        cloud.to_file(str(path))

        if show:
            import matplotlib.pyplot as plt

            plt.figure(figsize=(10, 8))
            plt.imshow(cloud, interpolation="bilinear")
            plt.axis("off")
            plt.show()
            plt.close()
        return path
