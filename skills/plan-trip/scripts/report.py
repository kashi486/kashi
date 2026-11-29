#!/usr/bin/env python3
"""把优化结果生成一个可以直接用浏览器打开的网页（单个 HTML 文件，数据内嵌）。

自动在每个目录里查找：
  trip.json + result.json          单城市每日路线（moaco.py）
  hotels.json                      候选酒店对比（compare_hotels.py）
  multicity.json + multicity_result.json   多城市方案（multicity.py）

网页内容：多城市时间线和帕累托图；每个城市的路线地图、每日行程、帕累托图、可排序的酒店对比表。
地图使用 Leaflet + OpenStreetMap 底图，需要联网；断网时其他内容照常显示。

用法：
  python3 report.py trips/三城 trips/北京 trips/杭州 trips/重庆 --out trips/三城/report.html --open
  python3 report.py trips/杭州 --open        # 默认写到第一个目录下的 report.html
"""
import argparse
import json
import os
import sys
import time
import webbrowser

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "report", "template.html")


def read(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def slim_trip(t):
    """只保留网页需要的字段，避免把整份原始数据塞进网页。"""
    trip = t["trip"]
    keep = ("destination", "start_date", "days", "hotel", "hotels", "hotel_candidates", "weather")
    return {
        **{k: trip[k] for k in keep if k in trip},
        "pois": [{k: p.get(k) for k in ("id", "name", "lat", "lng", "price", "score", "indoor", "source")}
                 for p in t.get("pois", [])],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成行程结果网页")
    ap.add_argument("dirs", nargs="+", help="行程目录（trips/<名称>）")
    ap.add_argument("--out", help="输出 HTML 路径，默认 <第一个目录>/report.html")
    ap.add_argument("--title", help="网页标题")
    ap.add_argument("--open", action="store_true", help="生成后用浏览器打开")
    args = ap.parse_args(argv)

    data = {"title": args.title, "generated_at": time.strftime("%Y-%m-%d %H:%M"), "multicity": None, "cities": []}
    for d in args.dirs:
        mres = read(os.path.join(d, "multicity_result.json"))
        if mres and data["multicity"] is None:
            mcfg = read(os.path.join(d, "multicity.json")) or {}
            keep = ("origin", "return_to", "start_date", "total_nights", "people", "rooms", "weights")
            data["multicity"] = {"config": {k: mcfg.get(k) for k in keep}, "result": mres}
        trip = read(os.path.join(d, "trip.json"))
        if trip:
            result = read(os.path.join(d, "result.json"))
            hotels = read(os.path.join(d, "hotels.json"))
            if not result and not hotels:
                print(f"提示：{d} 里有 trip.json，但还没有 result.json / hotels.json，跳过", file=sys.stderr)
                continue
            matrix = read(os.path.join(d, "matrix.json"))
            data["cities"].append({
                "name": trip["trip"].get("destination") or os.path.basename(os.path.normpath(d)),
                "trip": slim_trip(trip), "result": result, "hotels": hotels,
                "matrix_source": (matrix or {}).get("source"),
            })

    if not data["multicity"] and not data["cities"]:
        print("没有找到任何结果文件。请先运行 moaco.py / compare_hotels.py / multicity.py。", file=sys.stderr)
        return 1
    if not data["title"]:
        names = data["multicity"]["result"]["picks"]["recommended"]["order"] if data["multicity"] else \
            [c["name"] for c in data["cities"]]
        data["title"] = "、".join(names) + " 行程规划结果"

    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("__TITLE__", data["title"].replace("<", "&lt;")).replace("__DATA__", payload)
    out = args.out or os.path.join(args.dirs[0], "report.html")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"已生成 {out}（{len(html) // 1024} KB）")
    if args.open:
        webbrowser.open("file://" + os.path.abspath(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
