#!/usr/bin/env python3
"""比较候选酒店：假设分别住在每一家，各跑一遍多目标蚁群优化，看哪家让行程最省时、最省钱。

trip.json 里放 trip.hotel_candidates（携程上采集到的候选酒店）：
  {"name": "...", "lat": .., "lng": .., "price_per_night": 520, "rating": 4.7, "source": "..."}

先运行 route_matrix.py（它会把候选酒店一起算进路网矩阵），再运行本脚本：
  python3 compare_hotels.py trips/北京/trip.json --matrix trips/北京/matrix.json --md trips/北京/hotels.md

对每家酒店，比较的是"按你的权重选出的推荐路线"：
  - 通勤：交通加等待的总分钟数
  - 行程花费：门票加市内交通
  - 住宿费：price_per_night × 晚数 × 房间数
  - 评分、体验分

用"住宿费 + 行程花费、通勤、评分、体验分"四个目标标出帕累托最优的酒店，
再按 trip.hotel_weights（默认 cost 0.4 / time 0.3 / rating 0.3）给出推荐。
结果里的 commute_min_per_day 可以直接填进 multicity.json 的酒店信息里。
"""
import argparse
import copy
import json
import sys

from moaco import MOACO, Problem, pick, sol_to_json


def dominates(a, b, keys):
    return all(a[k] <= b[k] for k in keys) and any(a[k] < b[k] for k in keys)


def main(argv=None):
    ap = argparse.ArgumentParser(description="候选酒店对比（基于路线优化）")
    ap.add_argument("trip")
    ap.add_argument("--matrix", help="route_matrix.py 生成的矩阵（强烈建议）")
    ap.add_argument("--out", help="输出 JSON")
    ap.add_argument("--md", help="输出 Markdown")
    ap.add_argument("--iters", type=int, default=120)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    with open(args.trip, encoding="utf-8") as f:
        cfg = json.load(f)
    t = cfg["trip"]
    cands = t.get("hotel_candidates") or []
    if not cands:
        print("trip.json 里没有 trip.hotel_candidates", file=sys.stderr)
        return 1
    matrix = None
    if args.matrix:
        with open(args.matrix, encoding="utf-8") as f:
            matrix = json.load(f)
    keys = set(matrix["keys"]) if matrix else set()
    days = int(t["days"])
    nights = int(t.get("nights", days))
    rooms = int(t.get("rooms", 1))

    rows = []
    for i, c in enumerate(cands):
        c2 = copy.deepcopy(cfg)
        t2 = c2["trip"]
        t2.pop("hotels", None)
        hotel = dict(c)
        if f"cand:{i}" in keys:
            hotel["matrix_key"] = f"cand:{i}"
        elif matrix:
            print(f"提示：矩阵里没有「{c['name']}」，它的通勤按直线距离估算，请重新运行 route_matrix.py。",
                  file=sys.stderr)
        t2["hotel"] = hotel
        prob = Problem(c2, matrix if hotel.get("matrix_key") else None)
        sols = MOACO(prob, iters=args.iters, seed=args.seed).run()
        if not sols:
            rows.append({"name": c["name"], "feasible": False})
            continue
        rec = sol_to_json(prob, pick(prob, sols)["recommended"])
        o = rec["objectives"]
        hotel_cost = float(c.get("price_per_night", 0)) * nights * rooms
        stops = sum(len(d["stops"]) for d in rec["days"])
        rows.append({
            "name": c["name"], "feasible": True, "source": c.get("source"),
            "price_per_night": c.get("price_per_night"), "rating": c.get("rating"),
            "commute_min": o["time"], "commute_min_per_day": round(o["time"] / days),
            "trip_cost": o["cost"], "hotel_cost": round(hotel_cost), "total_cost": round(hotel_cost + o["cost"]),
            "experience": o["experience"], "stops": stops,
            "missing_must_visit": rec["missing_must_visit"], "plan": rec,
        })

    ok = [r for r in rows if r["feasible"]]
    if not ok:
        print("所有候选酒店都排不出可行路线，请检查 trip.json。", file=sys.stderr)
        return 1
    for r in ok:
        r["_neg_rating"] = -float(r["rating"] or 0)
        r["_neg_exp"] = -r["experience"]
    objs = ("total_cost", "commute_min", "_neg_rating", "_neg_exp")
    for r in ok:
        r["pareto"] = not any(dominates(o, r, objs) for o in ok if o is not r)

    w = t.get("hotel_weights", {"cost": 0.4, "time": 0.3, "rating": 0.3})
    cols = {"cost": "total_cost", "time": "commute_min", "rating": "_neg_rating"}
    wsum = sum(w.get(k, 0) for k in cols) or 1

    def norm(r, col):
        vals = [x[col] for x in ok]
        lo, hi = min(vals), max(vals)
        return 0 if hi - lo < 1e-9 else (r[col] - lo) / (hi - lo)

    for r in ok:
        r["weighted"] = round(sum(w.get(k, 0) / wsum * norm(r, col) for k, col in cols.items()), 3)
    ok.sort(key=lambda r: (not r["pareto"], r["weighted"]))
    best = min(ok, key=lambda r: r["weighted"])

    lines = [f"# 候选酒店对比（{t.get('destination', '')}，{days} 天 {nights} 晚）", "",
             "| 酒店 | 每晚 | 评分 | 通勤(分钟) | 每天通勤 | 门票+交通 | 住宿 | 合计 | 景点数 | 帕累托 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in ok:
        star = "⭐ " if r is best else ""
        lines.append(f"| {star}{r['name']} | ¥{r['price_per_night']} | {r['rating']} | {r['commute_min']} | "
                     f"{r['commute_min_per_day']} | ¥{r['trip_cost']} | ¥{r['hotel_cost']} | ¥{r['total_cost']} | "
                     f"{r['stops']} | {'✅' if r['pareto'] else ''} |")
    for r in rows:
        if not r["feasible"]:
            lines.append(f"| {r['name']} | 排不出可行路线 | | | | | | | | |")
    lines += ["", f"⭐ 按权重（花费 {w.get('cost', 0)} / 通勤 {w.get('time', 0)} / 评分 {w.get('rating', 0)}）推荐："
                  f"**{best['name']}**。",
              "帕累托 ✅ 表示：没有任何一家在合计花费、通勤、评分、体验上同时比它好。"]
    warn = [r["name"] for r in ok if r["missing_must_visit"]]
    if warn:
        lines.append(f"⚠️ 住在这些酒店时有必去景点排不进：{'、'.join(warn)}")
    md = "\n".join(lines)
    print(md)

    for r in ok:
        r.pop("_neg_rating"), r.pop("_neg_exp")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"recommended": best["name"], "hotels": rows}, f, ensure_ascii=False, indent=2)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(md + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
