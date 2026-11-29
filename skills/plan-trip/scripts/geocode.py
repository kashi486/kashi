#!/usr/bin/env python3
"""用 OpenStreetMap（Nominatim）查景点和酒店的坐标与开放时间，写回 trip.json。

免费、无需 Key。遵守 Nominatim 使用规则：每秒最多 1 次请求，只查必要的地点。

默认只查没有坐标或 coord_source 为 "estimated" 的地点。查到的位置离原估计超过
--max-shift-km（默认 15 公里）时不替换，只给出提示，避免同名地点查错城市。

用法：
  python3 geocode.py trips/杭州/trip.json            # 直接更新文件
  python3 geocode.py trips/杭州/trip.json --dry-run  # 只看结果不写入
  python3 geocode.py trips/杭州/trip.json --all      # 所有地点都重新查
"""
import argparse
import re
import sys

from _common import get_json, load_trip, save_json
from moaco import haversine_km

NOMINATIM = "https://nominatim.openstreetmap.org/search"


def candidates(name):
    """"灵隐寺·飞来峰" → 灵隐寺·飞来峰、灵隐寺、飞来峰；"浙江省博物馆（孤山馆区）" → 去掉括号再查。"""
    base = re.sub(r"[（(].*?[)）]", "", name).strip()
    out = [name, base] + [x.strip() for x in re.split(r"[·・/、]", base)]
    seen = []
    for c in out:
        if c and c not in seen:
            seen.append(c)
    return seen


def query(name, city):
    for c in candidates(name):
        res = get_json(NOMINATIM, {
            "q": f"{c} {city}".strip(), "format": "jsonv2", "limit": 1, "countrycodes": "cn",
            "accept-language": "zh-CN", "extratags": 1,
        }, min_interval=1.1)
        if res:
            return res[0]
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="OpenStreetMap 地理编码")
    ap.add_argument("trip")
    ap.add_argument("--all", action="store_true", help="所有地点都重新查")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-shift-km", type=float, default=15)
    args = ap.parse_args(argv)

    cfg = load_trip(args.trip)
    city = cfg["trip"].get("destination", "")
    places = [("景点", p) for p in cfg["pois"]]
    t = cfg["trip"]
    places += [("酒店", h) for h in (t.get("hotels") or ([t["hotel"]] if t.get("hotel") else []))]
    places += [("候选酒店", h) for h in t.get("hotel_candidates", [])]

    print(f"| 类型 | 名称 | 结果 | 坐标 | OSM 开放时间 |")
    print(f"|---|---|---|---|---|")
    for kind, p in places:
        need = args.all or "lat" not in p or p.get("coord_source", "estimated") == "estimated"
        if not need:
            continue
        hit = query(p.get("osm_query") or p["name"], city)
        if not hit:
            print(f"| {kind} | {p['name']} | 未找到，保留原坐标 | | |")
            continue
        lat, lng = float(hit["lat"]), float(hit["lon"])
        hours = (hit.get("extratags") or {}).get("opening_hours", "")
        if "lat" in p and haversine_km((p["lat"], p["lng"]), (lat, lng)) > args.max_shift_km:
            shift = haversine_km((p["lat"], p["lng"]), (lat, lng))
            print(f"| {kind} | {p['name']} | ⚠️ 偏离原坐标 {shift:.0f} km，未替换（{hit.get('display_name','')[:30]}） | | |")
            continue
        p["lat"], p["lng"] = round(lat, 6), round(lng, 6)
        p["coord_source"] = "osm"
        if hours:
            p["osm_opening_hours"] = hours
        print(f"| {kind} | {p['name']} | ✅ {hit.get('display_name','')[:30]} | {lat:.4f},{lng:.4f} | {hours} |")

    if not args.dry_run:
        save_json(args.trip, cfg)
        print(f"\n已写回 {args.trip}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
