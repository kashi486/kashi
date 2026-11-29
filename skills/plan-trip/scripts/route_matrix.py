#!/usr/bin/env python3
"""用 OSRM 路网（OpenStreetMap 数据）计算所有景点、酒店之间的驾车和步行时间、距离。

免费、无需 Key，默认使用 routing.openstreetmap.de 的公共服务（请勿高频调用）。
结果保存成 matrix.json，交给 moaco.py --matrix 使用：
  - 步行不超过 walk_max_min（默认 15 分钟）的路段按步行算，0 元；
  - 其余按打车算：路网驾车时间 + overhead_min，费用按公里数计算。
注意：OSRM 不含实时路况，高峰期实际打车时间会更长，可以调大 trip.json 里的 overhead_min。

用法：
  python3 route_matrix.py trips/杭州/trip.json --out trips/杭州/matrix.json
"""
import argparse
import sys
import time

from _common import get_json, load_trip, save_json
from moaco import node_list

SERVERS = {
    "car": "https://routing.openstreetmap.de/routed-car/table/v1/driving/",
    "foot": "https://routing.openstreetmap.de/routed-foot/table/v1/driving/",
}
MAX_COORDS = 90  # 公共服务对一次请求的坐标数有限制


def table(profile, coords):
    path = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in coords)
    res = get_json(SERVERS[profile] + path, {"annotations": "duration,distance"}, min_interval=1.5, timeout=60)
    if res.get("code") != "Ok":
        raise RuntimeError(f"OSRM 返回错误：{res.get('code')} {res.get('message', '')}")
    mins = [[(v or 0) / 60 if v is not None else None for v in row] for row in res["durations"]]
    kms = [[(v or 0) / 1000 if v is not None else None for v in row] for row in res["distances"]]
    return mins, kms


def main(argv=None):
    ap = argparse.ArgumentParser(description="OSRM 路网时间矩阵")
    ap.add_argument("trip")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    cfg = load_trip(args.trip)
    nodes = node_list(cfg)
    # 候选酒店也算进去，compare_hotels.py 会用到
    nodes += [(f"cand:{i}", h["name"], h["lat"], h["lng"])
              for i, h in enumerate(cfg["trip"].get("hotel_candidates", []))]
    seen, uniq = set(), []
    for n in nodes:
        if n[0] not in seen:
            seen.add(n[0])
            uniq.append(n)
    nodes = uniq
    if len(nodes) > MAX_COORDS:
        print(f"节点太多（{len(nodes)} 个，上限 {MAX_COORDS}），请先筛掉一些候选景点。", file=sys.stderr)
        return 1
    coords = [(n[2], n[3]) for n in nodes]
    result = {"keys": [n[0] for n in nodes], "names": [n[1] for n in nodes],
              "source": "OSRM / OpenStreetMap", "fetched_at": time.strftime("%Y-%m-%d %H:%M")}
    for profile in ("car", "foot"):
        mins, kms = table(profile, coords)
        result[f"{profile}_min"], result[f"{profile}_km"] = mins, kms
        print(f"{profile}: {len(mins)}×{len(mins)} 矩阵完成")
    # 找出路网上不可达的点（通常是坐标落在水面或山里）
    bad = [nodes[i][1] for i in range(len(nodes))
           if sum(1 for v in result["car_min"][i] if v is None) > len(nodes) // 2]
    if bad:
        print(f"⚠️ 这些地点在路网上基本不可达，请检查坐标：{'、'.join(bad)}", file=sys.stderr)
    save_json(args.out, result)
    print(f"已保存 {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
