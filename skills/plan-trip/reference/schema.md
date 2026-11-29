# trip.json 格式

```jsonc
{
  "trip": {
    "destination": "杭州",
    "start_date": "2026-12-05",     // 出发日期，weather.py 需要
    "days": 3,                      // 天数（必填）
    "day_start": "08:30",           // 每天出门时间，默认 09:00
    "day_end": "21:30",             // 最晚回到酒店时间，默认 21:00
    "max_active_hours": 9,          // 可选：每天最长在外时长（小时），控制节奏
    "min_active_hours": 5,          // 可选：每天至少游玩时长，避免某天空着
    "hotel": {"name": "...", "lat": 30.26, "lng": 120.165},
    "hotels": [ {...}, {...} ],     // 可选：每天住不同酒店时按天列出，优先于 hotel
    "hotel_candidates": [           // 可选：compare_hotels.py 比较的候选酒店
      {"name": "...", "lat": 30.24, "lng": 120.11, "price_per_night": 560, "rating": 4.8, "source": "https://hotels.ctrip.com/..."}
    ],
    "nights": 3,                    // 可选：住几晚，默认等于 days
    "rooms": 1,                     // 可选：房间数
    "hotel_weights": {"cost": 0.4, "time": 0.3, "rating": 0.3},  // 可选：酒店推荐权重
    "weights": {"time": 0.3, "cost": 0.2, "experience": 0.5}, // 选"推荐方案"用的权重
    "rain_penalty": 0.5,            // 可选：降雨概率 100% 时户外景点体验分打几折，默认 0.5
    "weather": [                    // weather.py 自动写入
      {"day": 1, "date": "2026-12-05", "desc": "小雨", "rain_prob": 60, "basis": "forecast"}
    ]
  },
  "transport": {                    // 可选，都有默认值
    "speed_kmh": 25,                // 市内平均速度
    "detour_factor": 1.3,           // 实际路程 ≈ 直线距离 × 系数
    "overhead_min": 10,             // 每段交通的固定耗时（等车、进出站）
    "cost_per_km": 2.5,             // 每公里交通费
    "base_fare": 0,                 // 每段起步价
    "walk_max_min": 15,             // 步行不超过这么多分钟就走路（0 元）
    "walk_speed_kmh": 4.5           // 没有路网矩阵时估算步行时间用
  },
  "pois": [
    {
      "id": "lingyin",
      "name": "灵隐寺·飞来峰",
      "lat": 30.2408, "lng": 120.1011,
      "open": "07:00", "close": "18:00",  // 必须在 close 之前游览完
      "duration_min": 150,          // 建议游览时长
      "price": 75,                  // 每人门票（元）
      "score": 9,                   // 体验分 0–10
      "must_visit": true,           // 可选：必去
      "indoor": false,              // 可选：室内景点不受下雨影响
      "days": [2, 3],               // 可选：只有第几天能去（闭馆日等）
      "source": "https://you.ctrip.com/...",  // 可选：信息来源页面
      "coord_source": "estimated",  // estimated = 估计；geocode.py 修正后变成 osm
      "osm_query": "灵隐寺",          // 可选：geocode 用这个名字查询
      "osm_opening_hours": "..."    // geocode.py 写入的 OSM 开放时间，供核对
    }
  ]
}
```

## 三个优化目标

| 目标 | 含义 | 方向 |
|---|---|---|
| time | 所有交通时间 + 等景点开门的时间 | 越小越好 |
| cost | 门票 + 市内交通费 | 越小越好 |
| experience | 去过景点的体验分之和 | 越大越好 |

约束（用约束支配处理，违反越少的解越优）：
- 必去景点都要去到
- 每天游玩时间不少于 `min_active_hours`

硬约束（直接排除不满足的路线）：
- 开放时间
- 回酒店时间
- 可去日期

## matrix.json（route_matrix.py 生成）

`keys` 是节点顺序：先景点 `poi:<id>`，再每天的酒店 `hotel:<第几天>`。
`car_min` / `car_km` / `foot_min` / `foot_km` 是对应的 N×N 矩阵。
moaco.py 用 `--matrix` 读取；缺少的节点自动回退到直线距离估算。

## multicity.json（multicity.py 使用）

```jsonc
{
  "origin": "上海",                 // 出发城市
  "return_to": "上海",              // 最后回到哪里；不返回就删掉这一项
  "start_date": "2026-12-10",
  "total_nights": 7,
  "people": 2, "rooms": 1,
  "fixed_order": false,             // true = 按 cities 的顺序走
  "cities": [
    {"name": "北京", "min_nights": 2, "max_nights": 3},
    {"name": "杭州", "min_nights": 2, "max_nights": 3},
    {"name": "重庆", "min_nights": 2, "max_nights": 3}
  ],
  "transfer_min": {"首都T3": 50, "大兴": 70},  // 可选：机场/车站到市区的分钟数（默认飞机 50、高铁 30）
  "weights": {"cost": 0.4, "time": 0.3, "comfort": 0.3},
  "transport": [                    // 从携程机票、火车票页面采集
    {"id": "MU5101", "mode": "飞机", "from": "上海", "to": "北京", "date": "2026-12-10",
     "dep": "07:00", "arr": "09:15", "price": 680,
     "from_station": "虹桥T2", "to_station": "首都T2",
     "direct": true, "on_time_rate": 0.88, "source": "https://flights.ctrip.com/..."},
    {"id": "G7", "mode": "高铁", "from": "北京", "to": "杭州", "date": "2026-12-13",
     "dep": "08:00", "arr": "13:00", "price": 626, "from_station": "北京南站", "to_station": "杭州东站"}
  ],
  "hotels": [
    {"city": "北京", "name": "...", "price_per_night": 600, "rating": 4.7,
     "commute_min_per_day": 80, "source": "..."}   // commute_min_per_day 可用 compare_hotels.py 的结果
  ]
}
```

日期规则：第一段在 start_date 出发，到达第一个城市。在城市住 n 晚后，在第 n 天之后那天出发去下一站。

三个目标：
- cost = 票价 × 人数 + 每晚价格 × 晚数 × 房间数
- time = 去站 + 提前到达（飞机 90 分钟、高铁 30 分钟）+ 行程 + 到市区，再加上酒店每天通勤 × 晚数
- comfort（不便指数）计分规则：
  - 07:30 前起飞：每早 30 分钟 +1
  - 22:00 后到达：每晚 30 分钟 +1
  - 经停或中转：+3
  - 准点率低于 80%：每低 1 个百分点 +0.2
  - 酒店评分低于 4.8：每低 0.1 分 +0.3
