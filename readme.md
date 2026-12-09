# 豆瓣影评爬虫助手

输入片名并选择豆瓣条目，或直接传入条目 ID、链接和片单。工具保存电影详情、豆瓣评分和星级分布、短评、长评及汇总 CSV，并根据采集到的短评统计星级和点赞加权平均分，生成中文词云。

## 豆瓣接口仅提供cookie时有效（不知道为啥）
## imdb接口受aws waf影响只能返回202

## 安装与运行

需要 Python 3.9 或更新版本。请在项目根目录执行以下命令。

```bash
python -m pip install -r requirements.txt
python movie_review.py
```

交互模式会列出搜索结果的片名、年份和条目 ID。输入列表序号选择条目，重名电影可根据年份核对。

```bash
# 传入片名，启动后选择搜索结果
python movie_review.py "肖申克的救赎"

# 用链接或 ID 直接采集，可一次指定多部电影
python movie_review.py "https://movie.douban.com/subject/1292052/" 1295644 --max-comments 50

# 从指定片单取前 5 个条目，长评只保存摘要
python movie_review.py --doulist 3090452 --limit 5 --no-full-reviews

# 用已有短评生成统计和词云，可读取旧版 comments.json 或 GLM 版短评 JSON
python movie_review.py --analyze /path/to/comments.json --out ./results

# 从单个 IMDb 条目采集，并根据标题查找豆瓣候选，使用 IMDb ID 核对
python movie_review.py --imdb-id tt0111161

# 从最多 300 条 IMDb 候选评论中，按评分档随机抽取最多 60 条
python movie_review.py --source imdb --imdb-id tt0111161 --imdb-review-groups positive,neutral,negative --max-reviews 60 --imdb-review-pool 300

# 分别抽取豆瓣短评和长评中的好评、中评、差评
python movie_review.py --source douban 1292052 --douban-review-groups positive,neutral,negative --max-comments 60 --max-douban-reviews 15 --douban-review-pool 100

# 通过指定公司的 IMDb 作品列表批量采集
python movie_review.py --source imdb --company-id co0000756 --limit 5
```

`asylum_scraper/run_scrape.py` 也可运行，使用同一套命令和参数。公司作品模式可使用 `--company-id`，或用 `--company-name` 和 `--seed-tconst` 从一部已知作品的公司致谢页查找公司 ID。

## 常用设置

| 参数 | 用途 |
| --- | --- |
| `--out 目录` | 指定输出目录，默认当前工作目录的 `data/` |
| `--limit N` | 每个平台最多处理 N 个条目，默认 30 |
| `--max-comments N` | 每部最多采集 N 条豆瓣短评，默认 100 |
| `--max-douban-reviews N` | 每部最多采集 N 条豆瓣长评，默认 10 |
| `--max-reviews N` | 每部最多采集 N 条 IMDb 评论，默认 30 |
| `--imdb-review-groups 类别` | IMDb 评论分档。`positive` 为 8–10 分，`neutral` 为 5–7 分，`negative` 为 1–4 分，`unrated` 为无评分 |
| `--imdb-review-pool N` | 每部最多读取 N 条 IMDb 候选评论，用于分组抽样 |
| `--douban-review-groups 类别` | 豆瓣短评和长评分档。`positive` 为 4–5 星，`neutral` 为 3 星，`negative` 为 1–2 星，`unrated` 为无评分 |
| `--douban-review-pool N` | 每部最多读取 N 条豆瓣候选短评和 N 条候选长评，用于各自抽样 |
| `--no-full-reviews` | 豆瓣长评只采集摘要 |
| `--no-skip-tv` | 同时采集豆瓣电视剧的评论，默认只保存电视剧详情 |
| `--no-analysis` | 仅采集和导出数据 |
| `--font 文件` | 指定支持中文的 `.ttf`、`.ttc` 或 `.otf` 字体 |
| `--show` | 生成词云后打开预览窗口 |
| `--save-html` | 把原始页面保存在输出目录的 `raw/` 中 |

评论数量可设为 `0` 以跳过对应类型。实际获取数量取决于页面可见范围和评论数量。词云默认使用系统中文字体，只保存 PNG。点赞加权平均星级仅计入有星级且有点赞的短评。没有可用评分时，`statistics.json` 中的加权平均值为 `null`。

分组参数接受用逗号分隔的类别，也可用 `all` 选择四档。`--source all` 可同时使用两套分组参数。原有 `--review-groups` 和 `--review-pool` 仍指 IMDb。

每种评论独立抽样，每个所选档位尽量分到相近的条数。某档候选不足时，余量由其他所选档补足。`--max-reviews`、`--max-comments` 和 `--max-douban-reviews` 分别控制每部影片最终保存的 IMDb 评论、豆瓣短评和豆瓣长评上限。省略候选上限时，每种评论按 100 和对应保存上限的 5 倍中的较大值读取候选。豆瓣长评只补充入选评论的全文。各平台的 CSV 汇总本次保存的评论，豆瓣的统计和词云使用本次保存的短评。

若评论页需要登录，可以使用自己的豆瓣登录会话。把 Cookie 保存在本地 `cookie.txt`，一行纯文本，再运行 `python movie_review.py 1292052 --douban-cookie-file cookie.txt`。也可用环境变量 `DOUBAN_COOKIE`。默认豆瓣请求间隔为 2.5–4.5 秒，遇到访问限制时会停止该平台的采集。汇总表中可查看登录要求和采集失败等状态。

## 输出文件

在线采集按条目 ID 保存数据，便于同时处理重名电影。在线汇总 CSV 采用 UTF-8 BOM 编码，便于在 Excel 中打开。

| 相对于输出目录的路径 | 内容 |
| --- | --- |
| `movies_master.csv` | 电影条目、平台评分和采集状态 |
| `douban/subjects/<ID>.json` | 豆瓣条目详情和站点星级分布 |
| `douban/comments/<ID>.json` | 短评原始字段，包括星级、点赞和正文 |
| `douban/reviews/<ID>.json` | 长评摘要及已获取的全文 |
| `douban/comments/<类别>/<ID>.json`、`douban/reviews/<类别>/<ID>.json` | 分组抽出的豆瓣短评、长评，缺少候选的所选档保存为空数组 |
| `douban/doulist_<ID>.json` | 本次读取的片单条目 |
| `douban/analysis/<ID>/statistics.json` | 短评星级数量、未评分数量及点赞加权平均星级 |
| `douban/analysis/<ID>/wordcloud.png` | 短评词云 |
| `douban_comments_all.csv`、`douban_reviews_all.csv` | 本次采集的豆瓣短评及长评汇总 |
| `imdb/`、`imdb_reviews_all.csv` | IMDb 条目或公司作品、详情和评论 |
| `imdb/reviews/<类别>/<IMDb ID>.json` | 分组模式下每部影片的各档评论，缺少候选的所选档保存为空数组 |
| `analysis/statistics.json`、`analysis/wordcloud.png` | `--analyze` 离线分析结果 |

![词云示例](./data/readme/example_wordcloud.png)

运行 `python smoke_test.py` 可用离线页面样例检查解析逻辑。

原始项目及反馈入口见 [Douban-MovieReview-Crawler](https://github.com/king-wang123/Douban-MovieReview-Crawler)。
