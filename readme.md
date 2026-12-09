# 电影评论采集与分析

原始项目地址：https://github.com/king-wang123/Douban-MovieReview-Crawler.git

项目入口是 `movie_review.py`。它可以按片名、豆瓣条目 ID 或链接、豆瓣片单采集豆瓣条目详情、短评和长评；也可以按 IMDb 作品 ID 或公司作品列表采集 IMDb 详情和用户评论。结果保存为 JSON 和 CSV，豆瓣短评还可生成星级统计与中文词云。

## 安装

需要 Python 3.9 或更新版本。在项目根目录运行：

```bash
python -m pip install -r requirements.txt
```

依赖以 `requirements.txt` 为准。词云需要中文字体；如果程序找不到字体，可用 `--font` 指定字体文件。

## 运行

```bash
# 不传参数时，交互输入豆瓣片名、条目 ID 或链接
python movie_review.py

# 按片名搜索豆瓣条目，再输入搜索结果序号
python movie_review.py "肖申克的救赎"

# 直接指定豆瓣条目；可同时传多个
python movie_review.py 1292052 "https://movie.douban.com/subject/1295644/" --max-comments 50

# 读取豆瓣片单，最多处理 5 个条目
python movie_review.py --doulist 3090452 --limit 5

# 只采集 IMDb 作品
python movie_review.py --source imdb --imdb-id tt0111161

# 从 IMDb 公司作品列表采集
python movie_review.py --source imdb --company-id co0000756 --limit 5

# 采集 IMDb 作品，并尝试匹配豆瓣条目
python movie_review.py --imdb-id tt0111161

# 对已有豆瓣短评 JSON 重新生成统计和词云
python movie_review.py --analyze data/douban/comments/1292052.json --out ./results
```

指定豆瓣输入时默认 `--source douban`；指定 IMDb 输入时默认 `--source all`，会按作品标题搜索豆瓣条目，并用豆瓣详情中的 IMDb ID 核对匹配。`--source imdb` 只采集 IMDb。`--source all` 需要 IMDb 输入。片名搜索需要交互选择；非交互运行请直接传豆瓣条目 ID 或链接。

豆瓣片单接受数字 ID 或 `https://www.douban.com/doulist/<ID>/` 格式的链接。IMDb 作品 ID 格式为 `tt` 加数字，公司 ID 格式为 `co` 加数字。`--imdb-id` 可重复指定。也可同时传 `--company-name` 和 `--seed-tconst`，从已知作品的公司致谢页查找公司 ID；已有 `--company-id` 时，`--company-name` 用于核对名称。

## 命令行参数

下列参数与当前 `python movie_review.py --help` 对应。

| 参数 | 作用及默认值 |
| --- | --- |
| `--source {imdb,douban,all}` | 采集平台；默认值由输入决定，见上文 |
| `--out 目录` | 输出目录，默认 `./data`，相对于运行时的当前目录 |
| `--limit N` | 每个平台最多处理的条目数，默认 `30`，必须大于 0 |
| `--max-comments N` | 每部最多保存的豆瓣短评数，默认 `100` |
| `--max-douban-reviews N` | 每部最多保存的豆瓣长评数，默认 `10` |
| `--max-reviews N` | 每部最多保存的 IMDb 评论数，默认 `30` |
| `--no-full-reviews` | 豆瓣长评只保存列表页摘要，不获取全文 |
| `--skip-tv`、`--no-skip-tv` | 豆瓣电视剧默认只保存详情；后者允许继续采集评论 |
| `--no-analysis` | 采集时跳过豆瓣短评统计和词云 |
| `--font 字体文件` | 为词云指定中文字体文件 |
| `--show` | 生成词云后打开预览窗口 |
| `--save-html` | 将部分采集页面保存到输出目录的 `raw/` |

评论数量设为 `0` 可跳过对应类型。实际获取数量取决于页面可访问情况和可见评论。豆瓣评论页可能要求登录，可用 `--douban-cookie-file cookie.txt` 从本地文件读取 Cookie，也可用 `--douban-cookie` 或环境变量 `DOUBAN_COOKIE`；优先级依次为文件、参数、环境变量。文件按 UTF-8 读取，内容为一行 Cookie 文本。

| 参数 | 作用及默认值 |
| --- | --- |
| `--doulist ID或链接` | 添加豆瓣片单中的条目 |
| `--imdb-id tt...` | 添加 IMDb 作品，可重复传入 |
| `--company-id co...` | 按 IMDb 公司 ID 读取作品列表 |
| `--company-name 名称`、`--seed-tconst tt...` | 从已知作品反查公司 ID；没有 `--company-id` 时两者需同时提供 |
| `--title-types 类型列表` | IMDb 公司作品类型，逗号分隔，默认 `movie` |
| `--sort 排序值` | 传给 IMDb 公司作品列表请求的排序参数，例如 `num_votes,desc` |
| `--douban-cookie Cookie`、`--douban-cookie-file 文件` | 提供豆瓣登录 Cookie |
| `--min-delay 秒`、`--max-delay 秒` | IMDb 请求间隔范围，默认 `1.0` 至 `2.0` 秒 |
| `--douban-min-delay 秒`、`--douban-max-delay 秒` | 豆瓣请求间隔范围，默认 `2.5` 至 `4.5` 秒 |

`--title-types` 的代码内类型名为 `movie`、`tv_movie`、`video`、`tv_series`、`tv_mini_series`、`short`、`tv_special`、`video_game`。请求间隔必须是有限的非负数，且最小值不能大于最大值。

### 按评分分组抽样

只有传入分组参数才会随机抽样。类别用逗号分隔，`all` 表示全部四档。各档尽量平均分配保存数量；某档候选不足时，其他已选档可补足。豆瓣短评和长评分别抽样。

| 参数 | 评分档位 |
| --- | --- |
| `--douban-review-groups 类别` | `positive` 4–5 星、`neutral` 3 星、`negative` 1–2 星、`unrated` 无评分 |
| `--imdb-review-groups 类别` | `positive` 8–10 分、`neutral` 5–7 分、`negative` 1–4 分、`unrated` 无评分 |

`--douban-review-pool N` 限制每部影片分别读取的豆瓣短评、长评候选数；`--imdb-review-pool N` 限制 IMDb 评论候选数。候选上限只能和对应分组参数一起使用，且必须大于 0。未指定时，候选上限为 `max(100, 对应保存上限 × 5)`。`--review-groups` 和 `--review-pool` 分别是 IMDb 两个参数的别名。

```bash
python movie_review.py --source douban 1292052 \
  --douban-review-groups positive,neutral,negative \
  --douban-review-pool 100 --max-comments 60 --max-douban-reviews 15

python movie_review.py --source imdb --imdb-id tt0111161 \
  --imdb-review-groups all --imdb-review-pool 300 --max-reviews 60
```

## 离线分析

`--analyze` 读取短评对象数组 JSON，可搭配 `--out`、`--font` 和 `--show` 使用，不与在线采集参数组合。短评正文使用 `content` 字段；星级使用 `rating` 或旧版 `stars`，点赞数使用 `votes` 或旧版 `upvote`。统计保存到 `<输出目录>/analysis/statistics.json`，有可用正文、词语和中文字体时还会生成 `wordcloud.png`。

统计包含 1–5 星数量、未评分数量和点赞加权平均星级。加权平均仅使用有星级且有点赞的短评；没有可用点赞时为 `null`。找不到中文字体时统计仍会保存，但词云生成失败。

## 输出文件

下表路径均相对于 `--out`。JSON 按作品 ID 保存；汇总 CSV 使用 UTF-8 BOM 编码。

| 路径 | 内容与生成条件 |
| --- | --- |
| `movies_master.csv` | 本次处理的条目、评分、匹配和采集状态；未获取任何条目且采集失败时不写入 |
| `douban/subjects/<ID>.json` | 获取成功的豆瓣条目详情及站点星级分布 |
| `douban/comments/<ID>.json`、`douban/reviews/<ID>.json` | 获取成功且未跳过的豆瓣短评、长评；长评全文可能缺失 |
| `douban/comments/<类别>/<ID>.json`、`douban/reviews/<类别>/<ID>.json` | 启用豆瓣分组时，分别保存所选档位的评论 |
| `douban/doulist_<ID>.json` | 成功读取的片单条目 |
| `douban/analysis/<ID>/statistics.json`、`douban/analysis/<ID>/wordcloud.png` | 成功获取短评且未使用 `--no-analysis` 时的统计；词云生成有条件 |
| `imdb/titles_all.json` | 本次选中的 IMDb 作品列表 |
| `imdb/details/<IMDb ID>.json`、`imdb/reviews/<IMDb ID>.json` | 获取成功的 IMDb 详情和评论 |
| `imdb/reviews/<类别>/<IMDb ID>.json` | 启用 IMDb 分组时，保存所选档位的评论 |
| `imdb/company_id.txt` | 通过公司名和已知作品成功反查到的公司 ID |
| `douban_comments_all.csv`、`douban_reviews_all.csv`、`imdb_reviews_all.csv` | 本次对应平台和评论类型的汇总；对应保存上限为 0 时不写入 |
| `analysis/statistics.json`、`analysis/wordcloud.png` | `--analyze` 的离线分析输出；词云生成有条件 |
| `raw/` | 使用 `--save-html` 时保存的部分原始页面 |

采集遇到登录要求或访问限制时，可能只有部分文件；具体状态可查看日志和 `movies_master.csv`。IMDb 返回 HTTP 202、403 或 429 时，代码会停止 IMDb 采集；豆瓣返回限制或验证页面时也会停止相应采集。

![词云示例](./data/readme/example_wordcloud.png)

## 离线检查

`python smoke_test.py` 使用模拟页面片段检查解析与评论分组逻辑，不访问网站。
