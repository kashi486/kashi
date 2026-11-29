#!/usr/bin/env python3
"""多城市行程：城市顺序 + 每城住几晚 + 每段航班/高铁 + 每城酒店，用多目标蚁群优化一起选。

三个目标（都越小越好）：
  cost     机票/车票 × 人数 + 酒店 × 晚数 × 房间数（元）
  time     门到门的路上时间：去机场/车站 + 提前到达 + 航程 + 到市区，
           再加上住在这家酒店时每天的市内通勤（来自 compare_hotels.py，可选）（分钟）
  comfort  不便程度：起飞太早、到得太晚、经停/中转、准点率低、酒店评分低

约束：每个城市住 min_nights–max_nights 晚，总晚数等于 total_nights。
某一段在对应日期没有采集到班次时，记为约束违反并在结果里提示去携程补采。

蚁群做的决策：
  城市顺序（上一城 → 下一城的信息素）、每城晚数、每段选哪个班次、每城选哪家酒店。
  每只蚂蚁随机抽一组目标权重，用非支配存档保存帕累托前沿，和 moaco.py 的做法一样。

用法：
  python3 multicity.py trips/三城/multicity.json --md trips/三城/multicity.md --out trips/三城/multicity_result.json
"""
import argparse
import datetime as dt
import json
import random
import sys

from moaco import Archive, fmt, hhmm

OBJ = ("cost", "time", "comfort")
DEFAULTS = {  # 每种交通方式：到/离站点的市内交通（分钟）、提前到达时间（分钟）
    "飞机": {"transfer": 50, "buffer": 90},
    "高铁": {"transfer": 30, "buffer": 30},
}


class Trip:
    def __init__(self, cfg):
        self.cfg = cfg
        self.origin = cfg["origin"]
        self.ret = cfg.get("return_to")
        self.start = dt.date.fromisoformat(cfg["start_date"])
        self.total = int(cfg["total_nights"])
        self.people = int(cfg.get("people", 1))
        self.rooms = int(cfg.get("rooms", 1))
        self.cities = cfg["cities"]
        self.fixed = bool(cfg.get("fixed_order", False))
        self.transfer = cfg.get("transfer_min", {})
        w = cfg.get("weights", {})
        self.weights = [float(w.get(k, 1.0)) for k in OBJ]
        self.legs = {}
        for i, o in enumerate(cfg.get("transport", [])):
            o.setdefault("id", f"opt{i}")
            o.setdefault("mode", "飞机")
            self.legs.setdefault((o["from"], o["to"], o["date"]), []).append(o)
        self.hotels = {}
        for h in cfg.get("hotels", []):
            self.hotels.setdefault(h["city"], []).append(h)
        mins = sum(c.get("min_nights", 1) for c in self.cities)
        maxs = sum(c.get("max_nights", self.total) for c in self.cities)
        if not mins <= self.total <= maxs:
            raise SystemExit(f"晚数设置矛盾：各城最少 {mins} 晚、最多 {maxs} 晚，但总共 {self.total} 晚")

    def leg_metrics(self, o):
        d = DEFAULTS.get(o["mode"], DEFAULTS["高铁"])
        dep, arr = hhmm(o["dep"]), hhmm(o["arr"])
        dur = arr - dep if arr >= dep else arr + 1440 - dep
        t_from = self.transfer.get(o.get("from_station", ""), d["transfer"])
        t_to = self.transfer.get(o.get("to_station", ""), d["transfer"])
        time = t_from + d["buffer"] + dur + t_to
        bad = 0.0
        if dep < hhmm("07:30"):
            bad += (hhmm("07:30") - dep) / 30
        arr_abs = dep + dur
        if arr_abs > hhmm("22:00"):
            bad += (arr_abs - hhmm("22:00")) / 30
        if o.get("direct") is False:
            bad += 3
        r = o.get("on_time_rate")
        if r is not None and float(r) < 0.8:
            bad += (0.8 - float(r)) * 20
        return float(o["price"]) * self.people, time, bad

    def hotel_metrics(self, h, nights):
        cost = float(h.get("price_per_night", 0)) * nights * self.rooms
        time = float(h.get("commute_min_per_day", 0)) * nights
        rating = h.get("rating")
        bad = max(0.0, 4.8 - float(rating)) * 3 if rating is not None else 1.0
        return cost, time, bad


class MultiCityACO:
    def __init__(self, trip, ants=30, iters=150, alpha=1.0, beta=2.0, rho=0.1, seed=None):
        self.t = trip
        self.ants, self.iters = ants, iters
        self.alpha, self.beta, self.rho = alpha, beta, rho
        self.rng = random.Random(seed)
        self.tau = [dict() for _ in OBJ]
        self.archive = Archive(40)

    def tv(self, k, key):
        return self.tau[k].get(key, 1.0)

    def choose(self, lam, items):
        """items: [(key, (eta_cost, eta_time, eta_comfort), payload)]"""
        ws = []
        for key, etas, _ in items:
            w = 1.0
            for k in range(3):
                w *= self.tv(k, key) ** (self.alpha * lam[k]) * etas[k] ** (self.beta * lam[k])
            ws.append(w)
        return self.rng.choices(items, weights=ws)[0]

    def construct(self, lam):
        T = self.t
        names = [c["name"] for c in T.cities]
        # 1. 城市顺序
        if T.fixed:
            order = list(range(len(names)))
        else:
            order, prev, left = [], T.origin, list(range(len(names)))
            while left:
                items = [(("order", prev, names[i]), (1, 1, 1), i) for i in left]
                i = self.choose(lam, items)[2]
                order.append(i)
                left.remove(i)
                prev = names[i]
        # 2. 每城晚数
        nights, remain = [], T.total
        for pos, i in enumerate(order):
            c = T.cities[i]
            rest = order[pos + 1:]
            lo_rest = sum(T.cities[j].get("min_nights", 1) for j in rest)
            hi_rest = sum(T.cities[j].get("max_nights", T.total) for j in rest)
            opts = [n for n in range(c.get("min_nights", 1), c.get("max_nights", T.total) + 1)
                    if lo_rest <= remain - n <= hi_rest]
            items = [(("nights", names[i], n), (1, 1, 1), n) for n in opts]
            n = self.choose(lam, items)[2]
            nights.append(n)
            remain -= n
        # 3. 交通段
        stops = [T.origin] + [names[i] for i in order] + ([T.ret] if T.ret else [])
        dates = [T.start]
        for n in nights:
            dates.append(dates[-1] + dt.timedelta(days=n))
        legs, missing = [], []
        cost = time = bad = 0.0
        for a in range(len(stops) - 1):
            frm, to, date = stops[a], stops[a + 1], dates[a].isoformat()
            opts = T.legs.get((frm, to, date), [])
            if not opts:
                missing.append(f"{frm}→{to} {date}")
                legs.append(None)
                continue
            items = []
            for o in opts:
                m = T.leg_metrics(o)
                items.append((("leg", o["id"]), (1 / (m[0] + 1), 1 / (m[1] + 1), 1 / (m[2] + 1)), (o, m)))
            o, m = self.choose(lam, items)[2]
            legs.append(o)
            cost, time, bad = cost + m[0], time + m[1], bad + m[2]
        # 4. 酒店
        hotels = []
        for pos, i in enumerate(order):
            cands = T.hotels.get(names[i], [])
            if not cands:
                hotels.append(None)
                continue
            items = []
            for h in cands:
                m = T.hotel_metrics(h, nights[pos])
                items.append((("hotel", names[i], h["name"]), (1 / (m[0] + 1), 1 / (m[1] + 1), 1 / (m[2] + 1)), (h, m)))
            h, m = self.choose(lam, items)[2]
            hotels.append(h)
            cost, time, bad = cost + m[0], time + m[1], bad + m[2]

        sig = [[names[i] for i in order], nights, [o["id"] if o else "-" for o in legs],
               [h["name"] if h else "-" for h in hotels]]
        return {"routes": sig, "objs": (cost, time, bad), "violation": len(missing),
                "order": [names[i] for i in order], "nights": nights, "dates": [d.isoformat() for d in dates],
                "stops": stops, "legs": legs, "hotels": hotels, "missing": missing}

    def components(self, s):
        prev, comps = self.t.origin, []
        for c, n in zip(s["order"], s["nights"]):
            comps += [("order", prev, c), ("nights", c, n)]
            prev = c
        comps += [("leg", o["id"]) for o in s["legs"] if o]
        comps += [("hotel", c, h["name"]) for c, h in zip(s["order"], s["hotels"]) if h]
        return comps

    def rebuild(self, s, legs, hotels):
        """换掉某一段班次或某家酒店后重新计算目标值。"""
        T = self.t
        cost = time = bad = 0.0
        for o in legs:
            if o:
                m = T.leg_metrics(o)
                cost, time, bad = cost + m[0], time + m[1], bad + m[2]
        for h, n in zip(hotels, s["nights"]):
            if h:
                m = T.hotel_metrics(h, n)
                cost, time, bad = cost + m[0], time + m[1], bad + m[2]
        sig = [s["order"], s["nights"], [o["id"] if o else "-" for o in legs], [h["name"] if h else "-" for h in hotels]]
        return dict(s, routes=sig, objs=(cost, time, bad), legs=legs, hotels=hotels)

    def polish(self):
        """局部搜索：对存档里的每个方案，逐个尝试替换单段班次或单家酒店（城市顺序和晚数不变）。"""
        T = self.t
        for s in list(self.archive.sols):
            for a, o in enumerate(s["legs"]):
                if o is None:
                    continue
                for alt in T.legs.get((s["stops"][a], s["stops"][a + 1], s["dates"][a]), []):
                    if alt is not o:
                        legs = list(s["legs"])
                        legs[a] = alt
                        self.archive.add(self.rebuild(s, legs, s["hotels"]))
            for p, h in enumerate(s["hotels"]):
                for alt in T.hotels.get(s["order"][p], []):
                    if h is not None and alt is not h:
                        hotels = list(s["hotels"])
                        hotels[p] = alt
                        self.archive.add(self.rebuild(s, s["legs"], hotels))

    def run(self):
        for it in range(self.iters):
            for _ in range(self.ants):
                x = [self.rng.expovariate(1) for _ in range(3)]
                self.archive.add(self.construct([v / sum(x) for v in x]))
            if it % 10 == 9 or it == self.iters - 1:
                self.polish()
            for k in range(3):
                for key in self.tau[k]:
                    self.tau[k][key] = max(0.01, self.tau[k][key] * (1 - self.rho))
            sols = self.archive.sols
            for k in range(3):
                vals = [s["objs"][k] for s in sols]
                lo, hi = min(vals), max(vals)
                for s in sols:
                    q = 1.0 if hi - lo < 1e-9 else (hi - s["objs"][k]) / (hi - lo)
                    for key in self.components(s):
                        self.tau[k][key] = min(10.0, self.tv(k, key) + 0.1 + q)
        return self.archive.sols


def representatives(trip, sols):
    feas = [s for s in sols if s["violation"] == 0] or sols
    lo = [min(s["objs"][k] for s in feas) for k in range(3)]
    hi = [max(s["objs"][k] for s in feas) for k in range(3)]
    ws = sum(trip.weights) or 1

    def score(s):
        return sum(trip.weights[k] / ws * (0 if hi[k] - lo[k] < 1e-9 else (s["objs"][k] - lo[k]) / (hi[k] - lo[k]))
                   for k in range(3))

    def best(k):  # 某个目标最优；平手时按综合得分
        return min(feas, key=lambda s: (round(s["objs"][k], 6), score(s)))

    return {"recommended": min(feas, key=score), "cheapest": best(0), "fastest": best(1), "most_comfortable": best(2)}


def to_json(s):
    return {"order": s["order"], "nights": s["nights"], "dates": s["dates"],
            "objectives": {"cost": round(s["objs"][0]), "time_min": round(s["objs"][1]),
                           "inconvenience": round(s["objs"][2], 1)},
            "legs": s["legs"], "hotels": s["hotels"], "missing_legs": s["missing"]}


def to_md(trip, reps, n_front):
    L = ["# 多城市行程方案（MOACO）", "", f"帕累托前沿共 {n_front} 个方案，代表方案：", "",
         "| 方案 | 路线 | 晚数 | 总花费 | 路上+通勤(小时) | 不便指数 |", "|---|---|---|---|---|---|"]
    labels = {"recommended": "⭐ 推荐", "cheapest": "最省钱", "fastest": "最省时", "most_comfortable": "最舒适"}
    for k, lab in labels.items():
        s = reps[k]
        route = " → ".join(s["stops"])
        L.append(f"| {lab} | {route} | {'/'.join(map(str, s['nights']))} | ¥{s['objs'][0]:.0f} | "
                 f"{s['objs'][1] / 60:.1f} | {s['objs'][2]:.1f} |")
    s = reps["recommended"]
    L += ["", "## ⭐ 推荐方案", ""]
    for a, o in enumerate(s["legs"]):
        frm, to = s["stops"][a], s["stops"][a + 1]
        if o is None:
            L.append(f"- **{s['dates'][a]}** {frm} → {to}：⚠️ 没有这一天的班次数据")
        else:
            st = f"（{o.get('from_station', '')} → {o.get('to_station', '')}）" if o.get("from_station") else ""
            L.append(f"- **{s['dates'][a]}** {frm} → {to}：{o['mode']} {o['id']} {o['dep']}–{o['arr']}{st}，"
                     f"¥{float(o['price']):g} × {trip.people} 人")
        if a < len(s["hotels"]):
            h = s["hotels"][a]
            if h:
                L.append(f"  - 在{to}住 {s['nights'][a]} 晚：{h['name']}，¥{h.get('price_per_night')}/晚，评分 {h.get('rating')}")
            else:
                L.append(f"  - 在{to}住 {s['nights'][a]} 晚：（还没有候选酒店）")
    leg_cost = sum(float(o["price"]) * trip.people for o in s["legs"] if o)
    L += ["", f"交通 ¥{leg_cost:.0f} + 住宿 ¥{s['objs'][0] - leg_cost:.0f} = **¥{s['objs'][0]:.0f}**"]
    if s["missing"]:
        L += ["", f"⚠️ 缺少这些班次数据，请在携程上搜索后补采：{'；'.join(s['missing'])}"]
    L += ["", "> 每个城市的晚数确定后，可以按城市分别建 trip.json（days = 晚数）规划每日路线。",
          "> 价格是采集时的价格，机票变动很快，预订前请在携程上再核对。"]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="多城市机票/高铁 + 酒店多目标优化")
    ap.add_argument("config")
    ap.add_argument("--out")
    ap.add_argument("--md")
    ap.add_argument("--iters", type=int, default=150)
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args(argv)
    with open(args.config, encoding="utf-8") as f:
        trip = Trip(json.load(f))
    sols = MultiCityACO(trip, iters=args.iters, seed=args.seed).run()
    front = sorted(sols, key=lambda s: (s["violation"], s["objs"]))
    reps = representatives(trip, front)
    md = to_md(trip, reps, len(front))
    print(md)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"picks": {k: to_json(v) for k, v in reps.items()},
                       "pareto_front": [to_json(s) for s in front]}, f, ensure_ascii=False, indent=2)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(md + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
