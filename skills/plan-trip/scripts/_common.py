"""脚本共用的小工具：带限速和重试的 HTTP JSON 请求、trip.json 读写。只用标准库。"""
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "trip-planner-plugin/0.2 (personal travel planning script)"
_last_call = {}


def _ssl_context():
    """python.org 版 Python 在 macOS 上常常没有根证书：依次尝试 certifi、系统证书文件，始终保持证书校验。"""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs():
        for path in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
            if os.path.exists(path):
                return ssl.create_default_context(cafile=path)
    return ctx


_CTX = _ssl_context()


def get_json(url, params=None, min_interval=1.0, retries=3, timeout=30):
    """GET 一个 JSON 接口。min_interval 是对同一主机两次请求的最小间隔（秒），遵守免费服务的使用规则。"""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    host = urllib.parse.urlparse(url).netloc
    for attempt in range(retries):
        wait = _last_call.get(host, 0) + min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            if attempt == retries - 1:
                raise RuntimeError(f"请求失败：{host}：{e}") from e
            time.sleep(2 * (attempt + 1))


def load_trip(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
