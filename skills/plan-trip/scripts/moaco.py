#!/usr/bin/env python3
"""多目标蚁群优化（MOACO）旅行路线规划器。

只用 Python 标准库，无需安装依赖，也不调用任何外部 API。

三个优化目标（都转换成"越小越好"）：
  1. time        交通时间 + 等待开门时间（分钟）
  2. cost        门票 + 市内交通费用（元）
  3. experience  体验分的负值（体验分越高越好）

约束：景点开放时间、每日最晚回酒店时间、景点可去的日期、必去景点。

算法要点：
  - 每个目标一张信息素矩阵（P-ACO 思路），每只蚂蚁随机抽一组目标权重，
    用加权乘积组合信息素和启发式信息，所以不同蚂蚁会探索帕累托前沿的不同区域。
  - 蚂蚁按天构造路线：每天从酒店出发，只选择能在关门前游览完、
    并且还能按时回酒店的景点；没有可选景点时这一天结束。
  - 每条日程再用 2-opt 局部搜索压缩交通时间。
  - 用非支配解存档保存帕累托前沿，超出容量时按拥挤距离裁剪。
  - 存档里的解按各目标的归一化质量往对应的信息素矩阵上释放信息素。

用法：
  python3 moaco.py trip.json --out result.json --md plan.md
"""
import argparse
import json
import math
import random
import sys

OBJ_KEYS = ("time", "cost", "experience")
OBJ_LABELS = {"time": "交通+等待(分钟)", "cost": "门票+交通(元)", "experience": "体验分"}


def hhmm(s):
    h, m = map(int, str(s).split(":"))
    return h * 60 + m


def fmt(t):
    t = int(round(t))
    return f"{t // 60:02d}:{t % 60:02d}"


def haversine_km(a, b):
    r = 6371.0
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def trip_hotels(trip):
    """每天住哪家酒店。没有定酒店时，暂用第一个候选酒店。"""
    days = int(trip["days"])
    hotels = list(trip.get("hotels") or ([trip["hotel"]] if trip.get("hotel") else trip["hotel_candidates"][:1]))
    while len(hotels) < days:
        hotels.append(hotels[-1])
    return hotels[:days]


def node_list(cfg):
    """返回所有节点的 (key, name, lat, lng)：先景点，再每天的酒店。route_matrix.py 也用它。
    酒店带 matrix_key 时用它作为矩阵里的键（compare_hotels.py 用来复用候选酒店的路网数据）。"""
    nodes = [(f"poi:{p.get('id', i)}", p["name"], p["lat"], p["lng"]) for i, p in enumerate(cfg["pois"])]
    nodes += [(h.get("matrix_key", f"hotel:{d + 1}"), h["name"], h["lat"], h["lng"])
              for d, h in enumerate(trip_hotels(cfg["trip"]))]
    return nodes


class Problem:
    def __init__(self, cfg, matrix=None):
        trip = cfg["trip"]
        self.days = int(trip["days"])
        self.day_start = hhmm(trip.get("day_start", "09:00"))
        self.day_end = hhmm(trip.get("day_end", "21:00"))
        # 每天最长在外游玩时长（小时）：控制节奏，避免某一天排得过满
        mah = trip.get("max_active_hours")
        if mah is not None:
            self.day_end = min(self.day_end, self.day_start + float(mah) * 60)
        # 每天至少游玩时长（小时）：不满足的天数计入约束违反，避免某天几乎空着
        self.min_active = float(trip.get("min_active_hours", 0)) * 60
        self.hotels = trip_hotels(trip)
        self.pois = cfg["pois"]
        self.n = len(self.pois)
        w = trip.get("weights", {})
        self.weights = [float(w.get(k, 1.0)) for k in OBJ_KEYS]

        tr = cfg.get("transport", {})
        speed = float(tr.get("speed_kmh", 25))
        detour = float(tr.get("detour_factor", 1.3))
        overhead = float(tr.get("overhead_min", 10))
        cpk = float(tr.get("cost_per_km", 2.5))
        base = float(tr.get("base_fare", 0))
        walk_max = float(tr.get("walk_max_min", 15))   # 步行不超过这么多分钟就走路过去
        walk_speed = float(tr.get("walk_speed_kmh", 4.5))

        nodes = node_list(cfg)
        coords = [(n[2], n[3]) for n in nodes]
        self.N = len(coords)
        self.hotel_node = [self.n + d for d in range(self.days)]
        self.tmin = [[0.0] * self.N for _ in range(self.N)]
        self.tcost = [[0.0] * self.N for _ in range(self.N)]
        self.km = [[0.0] * self.N for _ in range(self.N)]
        self.mode = [[""] * self.N for _ in range(self.N)]

        idx = {}
        if matrix:
            idx = {k: i for i, k in enumerate(matrix["keys"])}
            missing = [n[0] for n in nodes if n[0] not in idx]
            if missing:
                print(f"提示：路网矩阵里缺少 {len(missing)} 个节点，这些节点改用直线距离估算。"
                      "景点或酒店有改动时请重新运行 route_matrix.py。", file=sys.stderr)
        self.matrix_source = matrix.get("source") if matrix else None

        def lookup(table, a, b):
            v = matrix.get(table) if matrix else None
            if v is None or a not in idx or b not in idx:
                return None
            return v[idx[a]][idx[b]]

        for i in range(self.N):
            for j in range(self.N):
                if i == j:
                    continue
                a, b = nodes[i][0], nodes[j][0]
                car_min, car_km = lookup("car_min", a, b), lookup("car_km", a, b)
                foot_min, foot_km = lookup("foot_min", a, b), lookup("foot_km", a, b)
                if car_min is None or car_km is None:
                    car_km = haversine_km(coords[i], coords[j]) * detour
                    car_min = car_km / speed * 60
                if foot_min is None or foot_km is None:
                    foot_km = haversine_km(coords[i], coords[j]) * detour
                    foot_min = foot_km / walk_speed * 60
                if foot_min <= walk_max:
                    self.mode[i][j] = "步行"
                    self.tmin[i][j] = foot_min
                    self.km[i][j] = foot_km
                    self.tcost[i][j] = 0.0
                else:
                    self.mode[i][j] = "打车"
                    self.tmin[i][j] = car_min + overhead
                    self.km[i][j] = car_km
                    self.tcost[i][j] = base + cpk * car_km

        self.open = [hhmm(p.get("open", "00:00")) for p in self.pois]
        self.close = [hhmm(p.get("close", "23:59")) for p in self.pois]
        self.dur = [float(p.get("duration_min", 60)) for p in self.pois]
        self.price = [float(p.get("price", 0)) for p in self.pois]
        self.score = [float(p.get("score", 5)) for p in self.pois]
        self.must = [bool(p.get("must_visit", False)) for p in self.pois]
        self.allowed_days = [set(p["days"]) if p.get("days") else None for p in self.pois]
        self.indoor = [bool(p.get("indoor", False)) for p in self.pois]
        # 天气：下雨概率高的那天，户外景点体验分打折
        self.rain = [0.0] * self.days
        for w in trip.get("weather", []):
            d = int(w["day"]) - 1
            if 0 <= d < self.days:
                self.rain[d] = float(w.get("rain_prob", 0))
        self.rain_penalty = float(trip.get("rain_penalty", 0.5))

    def score_on(self, j, d):
        if self.indoor[j]:
            return self.score[j]
        return self.score[j] * (1 - self.rain_penalty * self.rain[d] / 100)

    def day_ok(self, j, d):
        a = self.allowed_days[j]
        return a is None or (d + 1) in a

    def simulate_day(self, d, route):
        """返回这一天的时间表；不可行时返回 None。"""
        h = self.hotel_node[d]
        t = self.day_start
        cur = h
        travel = wait = cost = 0.0
        stops = []
        for j in route:
            if not self.day_ok(j, d):
                return None
            tt = self.tmin[cur][j]
            arrive = t + tt
            start = max(arrive, self.open[j])
            leave = start + self.dur[j]
            if leave > self.close[j]:
                return None
            travel += tt
            wait += start - arrive
            leg_cost = self.tcost[cur][j]
            cost += leg_cost + self.price[j]
            stops.append({
                "poi": j, "travel_min": tt, "leg_cost": leg_cost, "mode": self.mode[cur][j],
                "arrive": arrive, "start": start, "leave": leave,
            })
            cur, t = j, leave
        if route:
            tt = self.tmin[cur][h]
            back = t + tt
            if back > self.day_end:
                return None
            travel += tt
            cost += self.tcost[cur][h]
        else:
            tt, back = 0.0, self.day_start
        return {"stops": stops, "back_travel_min": tt, "back_time": back,
                "travel": travel, "wait": wait, "cost": cost}

    def evaluate(self, routes):
        sched = []
        time_obj = cost_obj = exp = 0.0
        for d, r in enumerate(routes):
            s = self.simulate_day(d, r)
            if s is None:
                return None
            sched.append(s)
            time_obj += s["travel"] + s["wait"]
            cost_obj += s["cost"]
            exp += sum(self.score_on(j, d) for j in r)
        visited = {j for r in routes for j in r}
        violation = sum(1 for j in range(self.n) if self.must[j] and j not in visited)
        underfilled = [d for d, s in enumerate(sched) if s["back_time"] - self.day_start < self.min_active]
        violation += len(underfilled)
        return {"underfilled": underfilled, "routes": [list(r) for r in routes], "objs": (time_obj, cost_obj, -exp),
                "violation": violation, "schedule": sched}


def dominates(a, b):
    if a["violation"] != b["violation"]:
        return a["violation"] < b["violation"]
    fa, fb = a["objs"], b["objs"]
    return all(x <= y for x, y in zip(fa, fb)) and any(x < y for x, y in zip(fa, fb))


def signature(sol):
    return tuple(tuple(r) for r in sol["routes"])


def crowding(sols):
    m = len(sols)
    dist = [0.0] * m
    for k in range(3):
        order = sorted(range(m), key=lambda i: sols[i]["objs"][k])
        lo, hi = sols[order[0]]["objs"][k], sols[order[-1]]["objs"][k]
        dist[order[0]] = dist[order[-1]] = float("inf")
        if hi - lo < 1e-9:
            continue
        for a in range(1, m - 1):
            dist[order[a]] += (sols[order[a + 1]]["objs"][k] - sols[order[a - 1]]["objs"][k]) / (hi - lo)
    return dist


class Archive:
    def __init__(self, cap):
        self.cap = cap
        self.sols = []
        self.sigs = set()

    def add(self, sol):
        sig = signature(sol)
        if sig in self.sigs:
            return False
        if any(dominates(s, sol) or s["objs"] == sol["objs"] and s["violation"] == sol["violation"]
               for s in self.sols):
            return False
        self.sols = [s for s in self.sols if not dominates(sol, s)]
        self.sols.append(sol)
        if len(self.sols) > self.cap:
            cd = crowding(self.sols)
            worst = min(range(len(self.sols)), key=lambda i: cd[i])
            self.sols.pop(worst)
        self.sigs = {signature(s) for s in self.sols}
        return True


def two_opt(prob, d, route):
    """在单日路线上做 2-opt，压缩交通+等待时间，同时保持可行。"""
    best = list(route)
    s = prob.simulate_day(d, best)
    if s is None or len(best) < 3:
        return best
    best_val = s["travel"] + s["wait"]
    improved = True
    while improved:
        improved = False
        for i in range(len(best) - 1):
            for k in range(i + 1, len(best)):
                cand = best[:i] + best[i:k + 1][::-1] + best[k + 1:]
                cs = prob.simulate_day(d, cand)
                if cs is not None and cs["travel"] + cs["wait"] < best_val - 1e-6:
                    best, best_val, improved = cand, cs["travel"] + cs["wait"], True
    return best


class MOACO:
    def __init__(self, prob, ants=40, iters=200, alpha=1.0, beta=2.0, rho=0.1,
                 tau_min=0.01, tau_max=10.0, archive_cap=30, seed=None):
        self.p = prob
        self.ants, self.iters = ants, iters
        self.alpha, self.beta, self.rho = alpha, beta, rho
        self.tau_min, self.tau_max = tau_min, tau_max
        self.rng = random.Random(seed)
        self.tau = [[[1.0] * prob.N for _ in range(prob.N)] for _ in range(3)]
        self.archive = Archive(archive_cap)

    def random_weights(self):
        x = [self.rng.expovariate(1.0) for _ in range(3)]
        s = sum(x)
        return [v / s for v in x]

    def construct(self, lam):
        p = self.p
        unvisited = set(range(p.n))
        routes = []
        for d in range(p.days):
            h = p.hotel_node[d]
            cur, t, route = h, p.day_start, []
            while True:
                cands, weights = [], []
                for j in unvisited:
                    if not p.day_ok(j, d):
                        continue
                    tt = p.tmin[cur][j]
                    arrive = t + tt
                    start = max(arrive, p.open[j])
                    leave = start + p.dur[j]
                    if leave > p.close[j] or leave + p.tmin[j][h] > p.day_end:
                        continue
                    eta_time = 1.0 / (tt + (start - arrive) + 1.0)
                    eta_cost = 1.0 / (p.tcost[cur][j] + p.price[j] + 1.0)
                    eta_exp = p.score_on(j, d) + 0.1
                    etas = (eta_time, eta_cost, eta_exp)
                    w = 1.0
                    for k in range(3):
                        w *= self.tau[k][cur][j] ** (self.alpha * lam[k])
                        w *= etas[k] ** (self.beta * lam[k])
                    if p.must[j]:
                        w *= 5.0
                    cands.append((j, leave))
                    weights.append(w)
                if not cands:
                    break
                # 体验权重低的蚂蚁可以提前结束这一天（少去景点 = 更省时省钱）
                if route and self.rng.random() < 0.15 * (1 - lam[2]):
                    break
                j, leave = self.rng.choices(cands, weights=weights)[0]
                route.append(j)
                unvisited.discard(j)
                cur, t = j, leave
            routes.append(two_opt(p, d, route))
        return p.evaluate(routes)

    def deposit(self):
        sols = self.archive.sols
        if not sols:
            return
        for k in range(3):
            vals = [s["objs"][k] for s in sols]
            lo, hi = min(vals), max(vals)
            for s in sols:
                q = 1.0 if hi - lo < 1e-9 else (hi - s["objs"][k]) / (hi - lo)
                amount = 0.1 + q
                for d, r in enumerate(s["routes"]):
                    path = [self.p.hotel_node[d]] + r
                    for a, b in zip(path, path[1:]):
                        self.tau[k][a][b] = min(self.tau_max, self.tau[k][a][b] + amount)

    def run(self):
        for _ in range(self.iters):
            for _ in range(self.ants):
                sol = self.construct(self.random_weights())
                if sol is not None:
                    self.archive.add(sol)
            for k in range(3):
                mat = self.tau[k]
                for i in range(self.p.N):
                    row = mat[i]
                    for j in range(self.p.N):
                        row[j] = max(self.tau_min, row[j] * (1 - self.rho))
            self.deposit()
        return self.archive.sols


def pick(prob, sols):
    feasible = [s for s in sols if s["violation"] == 0] or sols
    mins = [min(s["objs"][k] for s in feasible) for k in range(3)]
    maxs = [max(s["objs"][k] for s in feasible) for k in range(3)]

    def norm(s, k):
        return 0.0 if maxs[k] - mins[k] < 1e-9 else (s["objs"][k] - mins[k]) / (maxs[k] - mins[k])

    wsum = sum(prob.weights) or 1.0
    rec = min(feasible, key=lambda s: sum(prob.weights[k] / wsum * norm(s, k) for k in range(3)))
    return {
        "recommended": rec,
        "fastest": min(feasible, key=lambda s: s["objs"][0]),
        "cheapest": min(feasible, key=lambda s: s["objs"][1]),
        "best_experience": min(feasible, key=lambda s: s["objs"][2]),
    }


def sol_to_json(prob, sol):
    days = []
    for d, (r, s) in enumerate(zip(sol["routes"], sol["schedule"])):
        stops = []
        for st in s["stops"]:
            poi = prob.pois[st["poi"]]
            stops.append({
                "id": poi.get("id", st["poi"]), "name": poi["name"],
                "travel_min": round(st["travel_min"]), "leg_cost": round(st["leg_cost"], 1),
                "arrive": fmt(st["arrive"]), "start": fmt(st["start"]), "leave": fmt(st["leave"]),
                "price": prob.price[st["poi"]], "score": round(prob.score_on(st["poi"], d), 1),
                "mode": st["mode"],
            })
        days.append({
            "day": d + 1, "hotel": prob.hotels[d]["name"], "stops": stops, "rain_prob": prob.rain[d],
            "back_to_hotel": fmt(s["back_time"]) if r else None,
            "travel_min": round(s["travel"]), "wait_min": round(s["wait"]), "cost": round(s["cost"], 1),
        })
    t, c, e = sol["objs"]
    visited = {j for r in sol["routes"] for j in r}
    return {
        "objectives": {"time": round(t), "cost": round(c, 1), "experience": round(-e, 1)},
        "missing_must_visit": [prob.pois[j]["name"] for j in range(prob.n) if prob.must[j] and j not in visited],
        "unvisited": [prob.pois[j]["name"] for j in range(prob.n) if j not in visited],
        "underfilled_days": [d + 1 for d in sol["underfilled"]],
        "days": days,
    }


def to_markdown(prob, picks, front):
    out = ["# 行程规划结果（MOACO）", ""]
    out.append(f"帕累托前沿共 {len(front)} 个非支配方案。下面是几个代表方案：")
    out.append("")
    out.append("| 方案 | 交通+等待(分钟) | 门票+交通(元) | 体验分 | 景点数 |")
    out.append("|---|---|---|---|---|")
    names = {"recommended": "⭐ 推荐（按你的权重）", "fastest": "最省时", "cheapest": "最省钱",
             "best_experience": "体验最佳"}
    for key, label in names.items():
        j = picks[key]
        o = j["objectives"]
        n = sum(len(d["stops"]) for d in j["days"])
        out.append(f"| {label} | {o['time']} | {o['cost']} | {o['experience']} | {n} |")
    rec = picks["recommended"]
    out += ["", "## ⭐ 推荐方案详细日程", ""]
    for d in rec["days"]:
        rain = f"，降雨概率 {d['rain_prob']:g}%" if d["rain_prob"] else ""
        out.append(f"### 第 {d['day']} 天（住 {d['hotel']}{rain}）")
        out.append("")
        if not d["stops"]:
            out.append("自由活动 / 休息日")
            out.append("")
            continue
        out.append(f"- {fmt(prob.day_start)} 从酒店出发")
        for s in d["stops"]:
            wait = "" if s["arrive"] == s["start"] else f"（{s['arrive']} 到达，等开门）"
            out.append(f"- {s['mode']}约 {s['travel_min']} 分钟 → **{s['start']}–{s['leave']} {s['name']}**"
                       f"{wait}，门票 ¥{s['price']:g}")
        out.append(f"- {d['back_to_hotel']} 回到酒店")
        out.append(f"- 当日：交通 {d['travel_min']} 分钟，等待 {d['wait_min']} 分钟，花费约 ¥{d['cost']}")
        out.append("")
    if rec["missing_must_visit"]:
        out.append(f"⚠️ 以下必去景点排不进去：{'、'.join(rec['missing_must_visit'])}，"
                   "可以考虑延长每天时间、增加天数或缩短游览时长。")
        out.append("")
    if rec["underfilled_days"]:
        out.append(f"⚠️ 第 {'、'.join(map(str, rec['underfilled_days']))} 天游玩时间不足最低要求，"
                   "景点可能不够，可以补充候选景点或调低 min_active_hours。")
        out.append("")
    if rec["unvisited"]:
        out.append(f"未安排的景点：{'、'.join(rec['unvisited'])}")
        out.append("")
    if prob.matrix_source:
        out.append(f"> 交通时间来自 {prob.matrix_source} 路网计算（不含实时路况）。价格以你截图时携程页面上的信息为准，出发前请再核对。")
    else:
        out.append("> 交通时间和费用按直线距离 × 绕路系数估算（可运行 route_matrix.py 换成真实路网时间），"
                   "价格以你截图时携程页面上的信息为准，出发前请再核对。")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="多目标蚁群优化旅行路线规划")
    ap.add_argument("trip", help="行程数据 JSON 文件")
    ap.add_argument("--out", help="输出完整结果 JSON")
    ap.add_argument("--md", help="输出 Markdown 行程单")
    ap.add_argument("--matrix", help="route_matrix.py 生成的路网时间矩阵 JSON")
    ap.add_argument("--ants", type=int, default=40)
    ap.add_argument("--iters", type=int, default=200)
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args(argv)

    with open(args.trip, encoding="utf-8") as f:
        cfg = json.load(f)
    matrix = None
    if args.matrix:
        with open(args.matrix, encoding="utf-8") as f:
            matrix = json.load(f)
    prob = Problem(cfg, matrix)
    sols = MOACO(prob, ants=args.ants, iters=args.iters, seed=args.seed).run()
    if not sols:
        print("没有找到可行方案：请检查开放时间、每日时间范围或酒店位置。", file=sys.stderr)
        return 1
    front = sorted(sols, key=lambda s: (s["violation"], s["objs"]))
    picks = {k: sol_to_json(prob, v) for k, v in pick(prob, front).items()}
    result = {"picks": picks, "pareto_front": [sol_to_json(prob, s) for s in front]}
    md = to_markdown(prob, picks, front)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(md + "\n")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
