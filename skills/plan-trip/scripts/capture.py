#!/usr/bin/env python3
"""携程页面采集：自动整页截图 + 保存页面文字，交给 agent 读取和筛选。

它只是替你"打开页面、往下滚、截图"，相当于自动翻页，不是批量爬虫：
  - 只打开你给的链接，或者你在弹出的浏览器里自己打开的页面；
  - 每个页面之间随机等待几秒，每次最多 20 个页面；
  - 浏览器窗口是可见的。遇到验证码或登录就暂停，等你在窗口里处理完再继续，
    不会尝试绕过任何验证。

两种模式：
  1) 给链接：
     python3 capture.py --out trips/杭州/captures "https://you.ctrip.com/sight/..." "https://hotels.ctrip.com/..."
  2) 跟随模式：弹出浏览器，你像平时一样浏览携程，每打开一个新页面就自动整页截图，关掉浏览器结束。
     python3 capture.py --out trips/杭州/captures --follow

每个页面保存到 <out>/<序号>_<标题>/：
  shot_01.png, shot_02.png …  整页截图，按屏切成多段，方便阅读
  text.txt                   页面可见文字（价格、时间以这里为准）
  meta.json                  链接、标题、采集时间

依赖：pip install playwright。默认使用你电脑上已安装的 Google Chrome；
没有的话运行 python3 -m playwright install chromium。
浏览器资料保存在 ~/.trip-planner/browser-profile（和你平时用的 Chrome 分开），
在里面登录过一次携程后，下次会保持登录。
"""
import argparse
import json
import os
import random
import re
import sys
import time

ALLOWED = re.compile(r"(^|\.)(ctrip\.com|trip\.com)$")
CHALLENGE = re.compile(r"(captcha|verify|slider|安全验证|滑动验证|拖动滑块|请完成验证|访问验证)", re.I)
MAX_PAGES = 20
SEGMENT_SCREENS = 2  # 每张截图包含几屏高度


def safe_name(s, n=30):
    s = re.sub(r"[\\/:*?\"<>|\s]+", "_", s or "page").strip("_")
    return s[:n] or "page"


def host_ok(url):
    from urllib.parse import urlparse
    return bool(ALLOWED.search(urlparse(url).hostname or ""))


def wait_for_human(page, timeout_s=300):
    """遇到验证码 / 登录页时暂停，等用户在可见窗口里自己处理。"""
    def blocked():
        try:
            url = page.url
            body = page.inner_text("body", timeout=3000)[:3000]
        except Exception:
            return False
        return bool(CHALLENGE.search(url) or CHALLENGE.search(body)) or "passport.ctrip.com" in url

    if not blocked():
        return True
    print("⏸  页面需要验证或登录，请在弹出的浏览器窗口里自己完成，完成后会自动继续（最多等 5 分钟）…", flush=True)
    end = time.time() + timeout_s
    while time.time() < end:
        time.sleep(3)
        if not blocked():
            print("▶  已继续", flush=True)
            page.wait_for_timeout(2000)
            return True
    print("⏹  等待超时，跳过这个页面", flush=True)
    return False


def lazy_scroll(page, max_steps=40):
    """慢慢滚到底，触发懒加载的图片和列表，再回到顶部。"""
    last = 0
    for _ in range(max_steps):
        page.mouse.wheel(0, 900)
        page.wait_for_timeout(random.randint(400, 800))
        h = page.evaluate("document.documentElement.scrollHeight")
        y = page.evaluate("window.scrollY + window.innerHeight")
        if y >= h - 5 and h == last:
            break
        last = h
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)


def capture(page, out_dir, idx):
    title = page.title()
    folder = os.path.join(out_dir, f"{idx:02d}_{safe_name(title)}")
    os.makedirs(folder, exist_ok=True)
    lazy_scroll(page)
    width = page.evaluate("document.documentElement.scrollWidth")
    height = page.evaluate("document.documentElement.scrollHeight")
    vh = page.evaluate("window.innerHeight")
    seg = vh * SEGMENT_SCREENS
    shots = []
    y, n = 0, 1
    while y < height and n <= 30:
        h = min(seg, height - y)
        path = os.path.join(folder, f"shot_{n:02d}.png")
        page.screenshot(path=path, full_page=True, clip={"x": 0, "y": y, "width": width, "height": h})
        shots.append(os.path.basename(path))
        y += seg
        n += 1
    text = page.inner_text("body")
    with open(os.path.join(folder, "text.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    meta = {"url": page.url, "title": title, "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "page_height": height, "shots": shots}
    with open(os.path.join(folder, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(f"✅ [{idx}] {title}  →  {folder}（{len(shots)} 张截图）", flush=True)
    return meta


def launch(p, profile, headless):
    os.makedirs(profile, exist_ok=True)
    kw = dict(user_data_dir=profile, headless=headless, viewport={"width": 1280, "height": 900},
              locale="zh-CN", timezone_id="Asia/Shanghai")
    try:
        return p.chromium.launch_persistent_context(channel="chrome", **kw)
    except Exception:
        return p.chromium.launch_persistent_context(**kw)


def run_urls(ctx, urls, out_dir, any_host):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    index = []
    for i, url in enumerate(urls[:MAX_PAGES], 1):
        if not any_host and not host_ok(url):
            print(f"跳过非携程链接：{url}（需要的话加 --any-host）")
            continue
        if i > 1:
            time.sleep(random.uniform(3, 6))
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception as e:
            print(f"⚠️ 打开失败或加载超时，仍尝试截图：{url}（{e.__class__.__name__}）")
        if not wait_for_human(page):
            continue
        index.append(capture(page, out_dir, i))
    if len(urls) > MAX_PAGES:
        print(f"只采集了前 {MAX_PAGES} 个链接。")
    return index


def run_follow(ctx, out_dir, any_host):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://www.ctrip.com/", wait_until="domcontentloaded")
    print("🌐 浏览器已打开。像平时一样浏览携程，每打开一个新页面会自动整页截图；关掉浏览器窗口结束。", flush=True)
    seen, index, idx = set(), [], 1
    while ctx.pages and idx <= MAX_PAGES:
        for pg in list(ctx.pages):
            try:
                url = pg.url
            except Exception:
                continue
            key = url.split("#")[0]
            if key in seen or not url.startswith("http") or (not any_host and not host_ok(url)):
                continue
            try:
                pg.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            if pg.url.split("#")[0] != key:  # 还在跳转
                continue
            if not wait_for_human(pg):
                seen.add(key)
                continue
            seen.add(key)
            try:
                index.append(capture(pg, out_dir, idx))
                idx += 1
            except Exception as e:
                print(f"⚠️ 截图失败：{url}（{e}）")
        try:
            ctx.pages[0].wait_for_timeout(1500)
        except Exception:
            break
    return index


def main(argv=None):
    ap = argparse.ArgumentParser(description="携程页面整页截图采集")
    ap.add_argument("urls", nargs="*", help="要采集的携程页面链接")
    ap.add_argument("--out", required=True, help="保存目录，例如 trips/杭州/captures")
    ap.add_argument("--follow", action="store_true", help="跟随模式：自动截图你在浏览器里打开的每个页面")
    ap.add_argument("--urls-file", help="每行一个链接的文本文件")
    ap.add_argument("--profile", default=os.path.expanduser("~/.trip-planner/browser-profile"))
    ap.add_argument("--headless", action="store_true", help="不显示浏览器窗口（遇到验证码时无法处理，不推荐）")
    ap.add_argument("--any-host", action="store_true", help="允许采集携程以外的网站")
    args = ap.parse_args(argv)

    urls = list(args.urls)
    if args.urls_file:
        with open(args.urls_file, encoding="utf-8") as f:
            urls += [l.strip() for l in f if l.strip() and not l.startswith("#")]
    if not urls and not args.follow:
        ap.error("请给出链接，或使用 --follow")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("缺少 Playwright。请先运行：\n  python3 -m pip install playwright\n"
              "如果电脑上没有 Google Chrome，再运行：python3 -m playwright install chromium", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    with sync_playwright() as p:
        ctx = launch(p, args.profile, args.headless)
        try:
            index = run_follow(ctx, args.out, args.any_host) if args.follow else \
                run_urls(ctx, urls, args.out, args.any_host)
        finally:
            try:
                ctx.close()
            except Exception:
                pass
    with open(os.path.join(args.out, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    print(f"\n共采集 {len(index)} 个页面，索引：{os.path.join(args.out, 'index.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
