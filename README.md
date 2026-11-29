# kashi · 携程旅行路线规划插件

一个 **Claude Code 插件**。分工是：**脚本获取信息，agent 筛选和决策**。

| 层 | 负责 | 实现 |
|---|---|---|
| 采集 | 携程页面整页截图 + 页面文字 | `capture.py`（Playwright，可见浏览器，遇到验证码交给你处理） |
| 补充 | 坐标、开放时间 | `geocode.py`（OpenStreetMap Nominatim） |
| 补充 | 真实路网的驾车 / 步行时间 | `route_matrix.py`（OSRM） |
| 补充 | 出行日天气 | `weather.py`（Open-Meteo） |
| 决策 | 提取、去重、打分、选酒店、权衡方案 | Claude（你的订阅） |
| 优化 | 多目标蚁群优化排每日路线 | `moaco.py` |

插件跑在你的 Claude 订阅里，用到的数据服务都免费，**不需要任何 API Key**。只有页面采集需要安装 Playwright，其余脚本只用 Python 标准库。

## 安装

在 Claude Code 里依次运行：

```
/plugin marketplace add kashi486/kashi
/plugin install ctrip-trip-planner@kashi
```

页面采集需要 Playwright（会使用你电脑上的 Google Chrome）：

```bash
python3 -m pip install playwright
```

没有安装 Chrome 的话，再运行 `python3 -m playwright install chromium`。

## 使用

1. 在 Claude Code 里输入 `/plan-trip`，或者直接说"帮我按携程上的信息规划 3 天杭州行程"。
2. 回答几个需求问题。
3. 提供携程页面，两种方式任选：
   - 把链接发过来；
   - 使用跟随模式：在弹出的浏览器里自己逛携程，每打开一个页面就自动整页截图。
4. 确认 agent 筛选出来的景点表，然后就能拿到行程。

行程数据保存在 `trips/<行程名>/` 下，包括 `captures/`、`trip.json`、`matrix.json`、`result.json` 和 `plan.md`。这个目录已经写进 `.gitignore`，不会被上传。

单独运行脚本：

```bash
S=skills/plan-trip/scripts
python3 $S/capture.py --out trips/杭州/captures --follow        # 跟随模式采集
python3 $S/geocode.py trips/杭州/trip.json                       # 修正坐标
python3 $S/route_matrix.py trips/杭州/trip.json --out trips/杭州/matrix.json
python3 $S/weather.py trips/杭州/trip.json
python3 $S/moaco.py trips/杭州/trip.json --matrix trips/杭州/matrix.json --md trips/杭州/plan.md
```

## 算法

| 部分 | 做法 |
|---|---|
| 目标 | ① 交通+等待时间 ↓ ② 门票+交通费 ↓ ③ 体验分 ↑ |
| 信息素 | 每个目标各一张信息素矩阵。每只蚂蚁随机抽一组目标权重，组合信息素和启发式信息（P-ACO 思路） |
| 路线构造 | 按天构造路线，满足开放时间、回酒店时间、闭馆日等约束。短距离自动选步行，其余打车 |
| 天气 | 下雨概率高的日子，户外景点体验分打折，算法会把室内景点往雨天挪 |
| 局部搜索 | 对每天的路线做 2-opt |
| 帕累托存档 | 保存非支配解，超出容量时按拥挤距离裁剪。必去景点和每日最少时长用约束支配处理 |
| 输出 | 帕累托前沿，加上推荐、最省时、最省钱、体验最佳四个代表方案 |

用示例数据试跑算法：

```bash
python3 skills/plan-trip/scripts/moaco.py examples/hangzhou.json --seed 42
```

数据格式见 [skills/plan-trip/reference/schema.md](skills/plan-trip/reference/schema.md)。

## 目录结构

```
.claude-plugin/
  plugin.json          插件信息
  marketplace.json     让这个仓库可以作为插件市场安装
skills/plan-trip/
  SKILL.md             Claude 执行的工作流程
  scripts/capture.py   携程页面整页截图采集
  scripts/geocode.py   OpenStreetMap 坐标与开放时间
  scripts/route_matrix.py  OSRM 路网时间矩阵
  scripts/weather.py   Open-Meteo 天气
  scripts/moaco.py     多目标蚁群优化算法
  reference/schema.md  trip.json 格式说明
examples/hangzhou.json 示例数据（坐标和价格仅供演示）
```

## 说明

- 页面采集只打开你给的链接，或者你自己浏览的页面：
  - 每次最多 20 页，页面之间会停顿几秒；
  - 不绕过验证码，不自动下单，也不做批量爬取。
  请按携程用户协议合理、少量地个人使用。
- OSRM 路网时间不含实时路况。价格以采集那一刻为准，出行前请在携程上再核对。
- 公共的 OSM、OSRM 和 Open-Meteo 服务有使用频率限制，脚本已内置限速，请不要高频运行。
