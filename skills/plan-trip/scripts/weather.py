#!/usr/bin/env python3
"""用 Open-Meteo 查出行日期的天气，写进 trip.json 的 trip.weather，供 moaco.py 调整户外景点。

免费、无需 Key。出行日期在 16 天以内用预报；更远的日期用去年同期的历史天气做参考，
结果里会标明 "basis": "forecast" 或 "last_year"。

需要 trip.start_date（如 "2026-12-10"）。

用法：
  python3 weather.py trips/杭州/trip.json
"""
import argparse
import datetime as dt
import sys

from _common import get_json, load_trip, save_json

FORECAST = "https://api.open-meteo.com/v1/forecast"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
DAILY = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max"
CODES = {0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "雾", 51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨",
         61: "小雨", 63: "中雨", 65: "大雨", 71: "小雪", 73: "中雪", 75: "大雪", 80: "阵雨", 81: "阵雨", 82: "强阵雨",
         95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "雷阵雨伴冰雹"}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Open-Meteo 天气")
    ap.add_argument("trip")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    cfg = load_trip(args.trip)
    t = cfg["trip"]
    if not t.get("start_date"):
        print("trip.json 里缺少 trip.start_date（例如 \"2026-12-10\"）", file=sys.stderr)
        return 1
    start = dt.date.fromisoformat(t["start_date"])
    end = start + dt.timedelta(days=int(t["days"]) - 1)
    h = t.get("hotel") or (t.get("hotels") or t["hotel_candidates"])[0]
    lat, lng = h["lat"], h["lng"]

    def fetch(basis):
        if basis == "forecast":
            url, s, e, daily = FORECAST, start, end, DAILY
        else:
            url, daily = ARCHIVE, DAILY.replace(",precipitation_probability_max", "")
            s, e = start.replace(year=start.year - 1), end.replace(year=end.year - 1)
        return get_json(url, {"latitude": lat, "longitude": lng, "daily": daily, "timezone": "Asia/Shanghai",
                              "start_date": s.isoformat(), "end_date": e.isoformat()})

    today = dt.date.today()
    basis = "forecast" if start >= today and (end - today).days <= 15 else "last_year"
    try:
        res = fetch(basis)
    except RuntimeError as err:
        if basis != "forecast":
            raise
        print(f"天气预报接口不可用（{err}），改用去年同期天气参考。", file=sys.stderr)
        basis = "last_year"
        res = fetch(basis)
    d = res["daily"]
    weather = []
    print("| 天 | 日期 | 天气 | 气温 | 降水 | 降雨概率 |")
    print("|---|---|---|---|---|---|")
    for i in range(len(d["time"])):
        precip = d["precipitation_sum"][i] or 0
        if basis == "forecast":
            prob = d["precipitation_probability_max"][i] or 0
        else:  # 历史数据没有概率，用当天降水量粗略换算
            prob = 0 if precip < 0.5 else 40 if precip < 5 else 70 if precip < 15 else 90
        w = {"day": i + 1, "date": (start + dt.timedelta(days=i)).isoformat(),
             "desc": CODES.get(d["weather_code"][i], str(d["weather_code"][i])),
             "t_max": d["temperature_2m_max"][i], "t_min": d["temperature_2m_min"][i],
             "precip_mm": precip, "rain_prob": prob, "basis": basis}
        weather.append(w)
        print(f"| {w['day']} | {w['date']} | {w['desc']} | {w['t_min']}–{w['t_max']}°C | {precip} mm | {prob}% |")
    if basis == "last_year":
        print("\n（出行日期超出 16 天预报范围，以上是去年同期的实际天气，仅供参考）")
    t["weather"] = weather
    if not args.dry_run:
        save_json(args.trip, cfg)
        print(f"已写回 {args.trip}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
