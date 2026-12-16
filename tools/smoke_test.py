# -*- coding: utf-8 -*-
"""冒烟测试：python tools/smoke_test.py http://127.0.0.1:8474

不写死示例书名，而是自动从第一个书库里找 pdf / epub / txt / mobi 各一本能用的。
"""

import html as html_module
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8474").rstrip("/")
FAILED = []
SKIPPED = []
PASSED = [0]


def request(path, method="GET", data=None, headers=None, timeout=30):
    url = path if path.startswith("http") else BASE + path
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "web-reading-smoke/1.0")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def get(path, headers=None, timeout=30):
    return request(path, headers=headers, timeout=timeout)


def check(name, condition, detail=""):
    if condition:
        PASSED[0] += 1
        print("ok - %s" % name)
    else:
        print("FAIL - %s %s" % (name, detail))
        FAILED.append(name)


def skip(name, reason=""):
    print("skip - %s %s" % (name, reason))
    SKIPPED.append(name)


def text(body):
    return body.decode("utf-8", "replace")


def query(**params):
    return "?" + urllib.parse.urlencode(params)


def reader_info(path):
    status, _headers, body = get(path)
    page = text(body)
    match = re.search(
        r'<script id="reader-data" type="application/json">(.*?)</script>',
        page, re.S,
    )
    if not match:
        return None, page, status
    payload = match.group(1).replace("<\\/", "</")
    return json.loads(payload), page, status


FILE_RE = re.compile(
    r'<li><a class="file" href="([^"]+)">.*?'
    r'<span class="name">(.*?)</span>',
    re.S,
)
DIR_RE = re.compile(r'<li><a class="dir" href="([^"]+)">', re.S)


def discover(max_dirs=60, max_depth=5, keep=4):
    """广度优先遍历第一个书库，返回 {类型: [(阅读页地址, 文件名), ...]}。"""
    found = {}
    queue = [(0, "", "/browse" + query(root=0))]
    visited = set()
    while queue and len(visited) < max_dirs:
        root_index, rel, url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        status, _headers, body = get(url, timeout=60)
        if status != 200:
            continue
        page = text(body)
        for raw_href, raw_name in FILE_RE.findall(page):
            href = html_module.unescape(raw_href)
            name = html_module.unescape(re.sub(r"<[^>]+>", "", raw_name))
            extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if extension in ("mobi", "azw3", "azw", "prc"):
                key = "mobi"
            elif extension in ("pdf", "epub", "txt"):
                key = extension
            else:
                continue
            bucket = found.setdefault(key, [])
            if len(bucket) < keep:
                bucket.append((href, name))
        depth = rel.count("/") + 1 if rel else 0
        if depth < max_depth:
            for raw_href in DIR_RE.findall(page):
                href = html_module.unescape(raw_href)
                parsed = urllib.parse.urlparse(href)
                params = urllib.parse.parse_qs(parsed.query)
                child = (params.get("path") or [""])[0]
                queue.append((root_index, child, href))
    return found


def prepared_ok(book_id):
    status, _headers, body = get("/api/prepare" + query(book=book_id),
                                 timeout=180)
    try:
        return status == 200 and json.loads(text(body)).get("ok") is True
    except ValueError:
        return False


def pick(candidates, validate, limit=3):
    """挑出第一本真正能读的（书库里有 0 字节的坏文件）。"""
    for url, name in candidates[:limit]:
        info, page, status = reader_info(url)
        if status == 200 and info and validate(info):
            return url, name, info, page
    return None


def main():
    status, _headers, body = get("/health")
    check("健康检查", status == 200 and text(body).strip() == "ok",
          "status=%s" % status)

    status, _headers, body = get("/")
    home = text(body)
    check("首页可访问", status == 200)
    check("首页显示书库列表", 'class="roots"' in home, home[:200])

    found = discover()
    print("发现：%s" % "、".join(
        "%s %d 本" % (kind, len(items)) for kind, items in sorted(found.items())
    ))

    pdf_page = ""
    epub_page = ""

    # ---------------------------------------------------------------- PDF
    pdf = pick(
        found.get("pdf", []),
        lambda info: get("/asset" + query(book=info["book"]),
                         timeout=120)[2].startswith(b"%PDF"),
    )
    if pdf:
        pdf_url, pdf_name, pdf_info, pdf_page = pdf
        pdf_id = pdf_info["book"]
        print("PDF：%s" % pdf_name[:60])
        check("打开 PDF 阅读页", True)
        check("PDF 使用 PDF.js",
              "pdf.min.js" in pdf_page and "page-input" in pdf_page)
        check("PDF 阅读页没有 EPUB.js", "epub.min.js" not in pdf_page)
        check("PDF 标题使用原始文件名",
              html_module.escape(pdf_name) in pdf_page or pdf_name in pdf_page)

        status, headers, body = get("/asset" + query(book=pdf_id))
        check("PDF 文件可下载", status == 200 and body.startswith(b"%PDF"))
        check("PDF Content-Type 正确",
              headers.get("Content-Type", "").startswith("application/pdf"))
        check("PDF 支持 Range", headers.get("Accept-Ranges") == "bytes")

        status, headers, body = get(
            "/asset" + query(book=pdf_id), headers={"Range": "bytes=0-99"},
        )
        check("Range 返回 206", status == 206, "status=%s" % status)
        check("Range 返回 100 字节", len(body) == 100, "len=%s" % len(body))
        check(
            "Range 头正确",
            headers.get("Content-Range", "").startswith("bytes 0-99/"),
            headers.get("Content-Range", ""),
        )

        status, headers, body = request(
            "/asset" + query(book=pdf_id), method="HEAD",
        )
        check("HEAD 返回长度", status == 200 and len(body) == 0 and
              int(headers.get("Content-Length", "0")) > 0)

        payload = json.dumps({
            "book": pdf_id,
            "kind": "pdf",
            "page": 2,
            "total": 3,
            "percent": 66.67,
            "locator": "2",
        }).encode("utf-8")
        status, _headers, body = request(
            "/api/progress", method="POST", data=payload,
            headers={"Content-Type": "application/json"},
        )
        check("保存 PDF 进度", status == 200)

        _pdf_info, pdf_again, _status = reader_info(pdf_url)
        check("重新打开 PDF 回到第 2 页",
              'id="page-input"' in pdf_again and 'value="2"' in pdf_again)

        status, _headers, body = get("/")
        check("首页显示继续阅读进度",
              "66%" in text(body) or "67%" in text(body))
    else:
        skip("PDF 相关测试", "书库里没有能打开的 pdf")

    # --------------------------------------------------------------- EPUB
    epub = pick(found.get("epub", []),
                lambda info: prepared_ok(info["book"]))
    if epub:
        epub_url, epub_name, epub_info, epub_page = epub
        epub_id = epub_info["book"]
        print("EPUB：%s" % epub_name[:60])
        check("打开 EPUB 阅读页", True)
        check("EPUB 使用 EPUB.js",
              "epub.min.js" in epub_page and "jszip.min.js" in epub_page)
        check("EPUB 阅读页没有 PDF.js", "pdf.min.js" not in epub_page)
        check("EPUB 标题使用原始文件名",
              html_module.escape(epub_name) in epub_page or epub_name in epub_page)

        status, _headers, body = get("/api/prepare" + query(book=epub_id),
                                     timeout=120)
        prepared = json.loads(text(body)) if body.startswith(b"{") else {}
        check("EPUB 准备接口", status == 200 and prepared.get("ok") is True,
              text(body)[:200])
        status, headers, body = get(prepared.get("url") or "/epub")
        check("EPUB 文件可读取", status == 200 and body.startswith(b"PK"),
              "status=%s" % status)
        check("EPUB Content-Type 正确",
              headers.get("Content-Type", "").startswith("application/epub+zip"))

        payload = json.dumps({
            "book": epub_id,
            "kind": "epub",
            "page": 0,
            "total": 0,
            "percent": 37.5,
            "locator": "epubcfi(/6/2!/4/2/2)",
        }).encode("utf-8")
        status, _headers, body = request(
            "/api/progress", method="POST", data=payload,
            headers={"Content-Type": "application/json"},
        )
        check("保存 EPUB 进度", status == 200 and json.loads(text(body)).get("ok"))

        status, _headers, body = get("/api/progress" + query(book=epub_id))
        saved = (json.loads(text(body)).get("progress") or {})
        check(
            "读取 EPUB 进度",
            abs(float(saved.get("percent") or 0) - 37.5) < 0.01 and
            saved.get("locator") == "epubcfi(/6/2!/4/2/2)",
            str(saved),
        )

        status, _headers, _body = get("/epub" + query(book=epub_id,
                                                      download="1"))
        check("EPUB 可下载原文件", status == 200 and
              _headers.get("Content-Disposition", "").startswith("attachment"))
    else:
        skip("EPUB 相关测试", "书库里没有能打开的 epub")

    # ---------------------------------------------------------------- TXT
    txt = pick(found.get("txt", []), lambda info: prepared_ok(info["book"]))
    if txt:
        txt_url, txt_name, txt_info, _txt_page = txt
        txt_id = txt_info["book"]
        print("TXT：%s" % txt_name[:60])
        check("打开 TXT 阅读页", True)
        status, _headers, body = get("/api/prepare" + query(book=txt_id),
                                     timeout=120)
        prepared = json.loads(text(body)) if body.startswith(b"{") else {}
        check("TXT 转换接口", status == 200 and prepared.get("ok") is True,
              text(body)[:200])
        status, _headers, body = get(prepared.get("url") or "/epub")
        check("TXT 转成的 EPUB 可读取", status == 200 and body.startswith(b"PK"))
        if body.startswith(b"PK"):
            check("TXT EPUB 含 mimetype", b"application/epub+zip" in body[:200])
    else:
        skip("TXT 相关测试", "书库里没有能打开的 txt")

    # --------------------------------------------------------------- MOBI
    mobi = found.get("mobi", [])[:1]
    if mobi:
        mobi_url, mobi_name = mobi[0]
        mobi_info, _mobi_page, status = reader_info(mobi_url)
        check("打开 MOBI/AZW3 阅读页", status == 200 and mobi_info is not None)
        mobi_id = mobi_info["book"] if mobi_info else ""
        status, _headers, body = get("/api/prepare" + query(book=mobi_id),
                                     timeout=300)
        prepared = json.loads(text(body)) if body.startswith(b"{") else {}
        if prepared.get("ok"):
            print("ok - calibre 转换 %s" % mobi_name[:40])
            PASSED[0] += 1
            status, _headers, body = get(prepared.get("url") or "/epub")
            check("转换后的 EPUB 可读取",
                  status == 200 and body.startswith(b"PK"))
        else:
            skip("calibre 转换", str(prepared.get("error"))[:80])
    else:
        skip("MOBI/AZW3 相关测试", "书库里没有 mobi/azw3")

    # ------------------------------------------------------------ 安全 / 静态
    status, _headers, _body = get("/browse" + query(root=0, path="../"))
    check("路径穿越被拒绝", status in (400, 403, 404), "status=%s" % status)

    status, _headers, _body = get("/asset" + query(book="not-a-book"))
    check("非法书号被拒绝", status == 404, "status=%s" % status)

    # 所有前端资源都必须由本站提供，不能指向 CDN
    status, _headers, body = get("/static/vendor/pdf.min.js")
    check("静态 PDF.js 可加载", status == 200 and b"pdfjsLib" in body[:2000])

    status, _headers, body = get("/static/vendor/pdf.worker.min.js")
    check("静态 PDF.js worker 可加载",
          status == 200 and len(body) > 500000, "len=%s" % len(body))

    status, _headers, body = get("/static/vendor/epub.min.js")
    check("静态 EPUB.js 可加载", status == 200 and b"ePub" in body[:500])

    status, _headers, body = get("/static/vendor/jszip.min.js")
    check("静态 JSZip 可加载", status == 200 and len(body) > 50000)

    status, _headers, body = get("/static/vendor/cmaps/UniGB-UCS2-H.bcmap")
    check("PDF 中文 CMap 可加载",
          status == 200 and len(body) > 100, "len=%s" % len(body))

    status, _headers, body = get("/static/vendor/standard_fonts/FoxitSerif.pfb")
    check("PDF 标准字体可加载",
          status == 200 and len(body) > 1000, "len=%s" % len(body))

    status, _headers, body = get("/static/reader.js")
    reader_js = text(body)
    check("阅读器 JS 指向本地 worker",
          "/static/vendor/pdf.worker.min.js" in reader_js)
    check("阅读器 JS 不含外部地址",
          "https://" not in reader_js and "http://" not in reader_js)

    for label, page in (("首页", home), ("PDF 阅读页", pdf_page),
                        ("EPUB 阅读页", epub_page)):
        if not page:
            continue
        check("%s不引用外部资源" % label,
              not re.search(r'(?:src|href)="https?://', page))

    status, _headers, _body = get("/no-such-page")
    check("未知页面返回 404", status == 404)

    if FAILED:
        print("\n失败 %d 项：%s" % (len(FAILED), "、".join(FAILED)))
        if SKIPPED:
            print("跳过 %d 项：%s" % (len(SKIPPED), "、".join(SKIPPED)))
        return 1
    print("\n通过 %d 项" % PASSED[0])
    if SKIPPED:
        print("跳过 %d 项：%s" % (len(SKIPPED), "、".join(SKIPPED)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
