#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
热榜台 2.0 · 本地服务
零依赖（Python 标准库），默认 http://127.0.0.1:8765

接口：
  GET /api/hot?src=weibo|baidu|zhihu|douyin|toutiao|bilibili|thepaper|douban|all
  GET /api/sources
"""
import json
import os
import re
import ssl
import sys
import time
import threading
import urllib.request
import urllib.parse
import http.cookiejar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("HOT_PORT", "8766"))
CACHE_TTL = 180

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1")

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


def load_list(name):
    path = os.path.join(BASE, name)
    out = []
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            out.append(line)
    return out


def load_topics():
    items = []
    for line in load_list("topics.txt"):
        if "|" in line:
            w, wt = line.rsplit("|", 1)
            try:
                items.append((w.strip(), int(wt)))
            except ValueError:
                items.append((w.strip(), 1))
        else:
            items.append((line, 1))
    # 长词优先，避免短词先命中
    items.sort(key=lambda x: -len(x[0]))
    return items


FILTER = load_list("filter.txt")
TOPICS = load_topics()


def http_get(url, ua=UA, referer=None, opener=None, timeout=12):
    headers = {
        "User-Agent": ua,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    op = opener or urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=SSL_CTX))
    with op.open(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def fmt_hot(v):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return ""
    if n >= 100000000:
        return "%.1f亿" % (n / 1e8)
    if n >= 10000:
        return "%.1f万" % (n / 1e4)
    return str(n)


def score_of(title):
    s, hits = 0, []
    for w, wt in TOPICS:
        if w in title:
            s += wt
            hits.append(w)
    return s, hits


def blocked(title):
    for w in FILTER:
        if w in title:
            return True
    return False


# ---------------- 各源抓取 ----------------

def fetch_weibo():
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cj),
        urllib.request.HTTPSHandler(context=SSL_CTX))
    try:
        http_get("https://weibo.com/", opener=op, timeout=10)
    except Exception:
        pass
    raw = http_get("https://weibo.com/ajax/side/hotSearch",
                   referer="https://weibo.com/", opener=op)
    j = json.loads(raw)
    out = []
    for i, it in enumerate(j.get("data", {}).get("realtime", [])[:50], 1):
        title = it.get("word") or it.get("note") or ""
        if not title:
            continue
        out.append({
            "rank": i,
            "title": title,
            "hot": fmt_hot(it.get("num")),
            "label": it.get("label_name") or it.get("icon_desc") or "",
            "url": "https://s.weibo.com/weibo?q=" + urllib.parse.quote(title),
        })
    return out


def fetch_baidu():
    raw = http_get("https://top.baidu.com/api/board?platform=wise&tab=realtime")
    j = json.loads(raw)
    block = j["data"]["cards"][0]["content"][0]["content"]
    out = []
    for it in block:
        title = it.get("word") or ""
        if not title:
            continue
        out.append({
            "rank": len(out) + 1,
            "title": title,
            "_force_block": bool(it.get("isTop")),
            "hot": fmt_hot(it.get("hotScore")),
            "label": "置顶" if it.get("isTop") else (it.get("hotTag") if it.get("hotTag") not in ("0", None, "") else ""),
            "url": it.get("url") or ("https://www.baidu.com/s?wd=" + urllib.parse.quote(title)),
        })
    return out


def fetch_zhihu():
    raw = http_get("https://api.zhihu.com/topstory/hot-list?limit=50")
    j = json.loads(raw)
    out = []
    for it in j.get("data", []):
        t = it.get("target", {}) or {}
        title = t.get("title") or ""
        if not title:
            continue
        detail = it.get("detail_text") or ""
        m = re.search(r"([\d.]+\s*[万亿]?)", detail)
        out.append({
            "rank": len(out) + 1,
            "title": title,
            "hot": (m.group(1).replace(" ", "") if m else ""),
            "label": "热" if "热" in detail else "",
            "url": "https://www.zhihu.com/question/%s" % t.get("id", ""),
        })
    return out


def fetch_douyin():
    raw = http_get("https://aweme.snssdk.com/aweme/v1/hot/search/list/",
                   ua=MOBILE_UA, referer="https://www.douyin.com/")
    j = json.loads(raw)
    out = []
    for it in j.get("data", {}).get("word_list", []):
        title = it.get("word") or ""
        if not title:
            continue
        out.append({
            "rank": len(out) + 1,
            "title": title,
            "hot": fmt_hot(it.get("hot_value")),
            "label": "热" if it.get("label") in (1, 2, 3) else "",
            "url": "https://www.douyin.com/search/" + urllib.parse.quote(title),
        })
    return out


def fetch_toutiao():
    raw = http_get("https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc",
                   referer="https://www.toutiao.com/")
    j = json.loads(raw)
    out = []
    for it in j.get("data", []):
        title = it.get("Title") or ""
        if not title:
            continue
        out.append({
            "rank": len(out) + 1,
            "title": title,
            "hot": fmt_hot(it.get("HotValue")),
            "label": it.get("Label") or "",
            "url": it.get("Url") or ("https://www.toutiao.com/search/?keyword=" + urllib.parse.quote(title)),
        })
    return out


def fetch_bilibili():
    raw = http_get("https://api.bilibili.com/x/web-interface/ranking/v2?rid=0&type=all",
                   referer="https://www.bilibili.com/")
    j = json.loads(raw)
    out = []
    for it in j.get("data", {}).get("list", [])[:50]:
        title = it.get("title") or ""
        if not title:
            continue
        out.append({
            "rank": len(out) + 1,
            "title": title,
            "hot": fmt_hot(it.get("stat", {}).get("view")),
            "label": (it.get("owner", {}) or {}).get("name", ""),
            "url": "https://www.bilibili.com/video/" + (it.get("bvid") or ""),
        })
    return out


def fetch_thepaper():
    raw = http_get("https://cache.thepaper.cn/contentapi/wwwIndex/rightSidebar")
    j = json.loads(raw)
    out = []
    for it in j.get("data", {}).get("hotNews", []):
        title = it.get("name") or ""
        if not title:
            continue
        cid = it.get("contId") or ""
        out.append({
            "rank": len(out) + 1,
            "title": title,
            "hot": "",
            "label": it.get("pubTime") or "",
            "url": it.get("link") or ("https://www.thepaper.cn/newsDetail_forward_" + str(cid)),
        })
    return out


def fetch_douban():
    raw = http_get("https://movie.douban.com/j/search_subjects?type=movie&tag=%E7%83%AD%E9%97%A8&page_limit=30",
                   referer="https://movie.douban.com/")
    j = json.loads(raw)
    out = []
    for it in j.get("subjects", [])[:30]:
        title = it.get("title") or ""
        if not title:
            continue
        out.append({
            "rank": len(out) + 1,
            "title": title,
            "hot": ("评分 " + it.get("rate", "")) if it.get("rate") else "",
            "label": "电影",
            "url": it.get("url") or "",
        })
    return out


SOURCES = {
    "weibo":    {"name": "微博",   "fn": fetch_weibo,    "key": True},
    "baidu":    {"name": "百度",   "fn": fetch_baidu,    "key": True},
    "zhihu":    {"name": "知乎",   "fn": fetch_zhihu,    "key": True},
    "douyin":   {"name": "抖音",   "fn": fetch_douyin,   "key": True},
    "toutiao":  {"name": "头条",   "fn": fetch_toutiao,  "key": True},
    "thepaper": {"name": "澎湃",   "fn": fetch_thepaper, "key": True},
    "bilibili": {"name": "B站",    "fn": fetch_bilibili, "key": False},
    "douban":   {"name": "豆瓣",   "fn": fetch_douban,   "key": False},
}

_cache = {}
_lock = threading.Lock()


def get_source(src):
    now = time.time()
    with _lock:
        c = _cache.get(src)
        if c and now - c[0] < CACHE_TTL:
            return c[1]
    fn = SOURCES[src]["fn"]
    items = fn()
    cleaned = []
    for it in items:
        # 2.0 把打分交给前端：每个人选的主题不一样，服务端不该替他决定
        it["score"] = 0
        it["hits"] = []
        it["blocked"] = bool(it.get("_force_block"))
        cleaned.append(it)
    data = {
        "src": src,
        "name": SOURCES[src]["name"],
        "ts": int(now),
        "items": cleaned,
    }
    with _lock:
        _cache[src] = (now, data)
    return data


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/sources":
            data = [{"key": k, "name": v["name"]} for k, v in SOURCES.items()]
            return self._send(200, json.dumps(data, ensure_ascii=False))
        if path == "/api/hot":
            srcs = qs.get("src", ["all"])[0]
            if srcs == "all":
                keys = list(SOURCES.keys())
                result = {}
                with ThreadPoolExecutor(max_workers=8) as ex:
                    futs = {k: ex.submit(get_source, k) for k in keys}
                    for k, f in futs.items():
                        try:
                            result[k] = f.result(timeout=25)
                        except Exception as e:
                            result[k] = {"src": k, "name": SOURCES[k]["name"],
                                         "error": str(e)[:120], "items": []}
                return self._send(200, json.dumps(result, ensure_ascii=False))
            if srcs not in SOURCES:
                return self._send(404, json.dumps({"error": "unknown source"}))
            try:
                return self._send(200, json.dumps(get_source(srcs), ensure_ascii=False))
            except Exception as e:
                return self._send(500, json.dumps({"error": str(e)[:200]}, ensure_ascii=False))

        # 静态文件
        if path in ("/", ""):
            path = "/index.html"
        fp = os.path.join(BASE, path.lstrip("/").replace("..", ""))
        if os.path.isfile(fp):
            ext = os.path.splitext(fp)[1].lower()
            ctype = {".html": "text/html; charset=utf-8",
                     ".css": "text/css; charset=utf-8",
                     ".js": "application/javascript; charset=utf-8",
                     ".png": "image/png", ".svg": "image/svg+xml",
                     ".ico": "image/x-icon"}.get(ext, "application/octet-stream")
            with open(fp, "rb") as f:
                return self._send(200, f.read(), ctype)
        return self._send(404, "not found", "text/plain; charset=utf-8")


def collect_all():
    """抓全部源；失败或为空的源沿用旧快照里的数据，避免一次网络抖动把整页清空。"""
    old = {}
    sp = os.path.join(BASE, "snapshot2.json")
    if os.path.exists(sp):
        try:
            with open(sp, "r", encoding="utf-8") as f:
                old = json.load(f)
        except Exception:
            old = {}
    result = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {k: ex.submit(get_source, k) for k in SOURCES}
        for k, f in futs.items():
            try:
                d = f.result(timeout=30)
                if not d.get("items"):
                    raise ValueError("empty")
                result[k] = d
            except Exception as e:
                prev = old.get(k)
                if prev and prev.get("items"):
                    prev = dict(prev)
                    prev["_stale"] = True
                    prev["_err"] = str(e)[:100]
                    result[k] = prev
                    print("  %-9s 抓取失败，沿用上次数据" % k)
                else:
                    result[k] = {"src": k, "name": SOURCES[k]["name"],
                                 "error": str(e)[:120], "items": [], "ts": int(time.time())}
                    print("  %-9s 抓取失败，无旧数据" % k)
    return result


def write_snapshot(path=None):
    path = path or os.path.join(BASE, "snapshot2.json")
    data = collect_all()
    total = sum(len(v.get("items", [])) for v in data.values())
    ok = sum(1 for v in data.values() if v.get("items"))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    print("快照已写入 %s  |  %d/%d 个源可用  |  %d 条" % (os.path.basename(path), ok, len(SOURCES), total))
    return data


def main():
    if "--snapshot" in sys.argv:
        args = [a for a in sys.argv[1:] if not a.startswith("--")]
        out = args[0] if args else None
        write_snapshot(out)
        return

    port = PORT
    while True:
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            port += 1
            if port > PORT + 20:
                print("端口被占用，请关闭占用程序后重试")
                return
    print("热榜台 2.0 已启动：http://127.0.0.1:%d" % port)
    print("关闭此窗口即停止服务")
    url = "http://127.0.0.1:%d" % port
    try:
        import webbrowser
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    except Exception:
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
