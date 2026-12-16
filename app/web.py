# -*- coding: utf-8 -*-
"""HTTP 服务：文件浏览 + PDF.js / EPUB.js 阅读器。

* 浏览页和阅读器外壳由服务器渲染
* PDF 用 PDF.js 在浏览器里连续滚动渲染
* EPUB / TXT / MOBI / AZW3 统一用 EPUB.js 阅读
* 阅读进度保存在服务器 SQLite 里（PDF 记页码，EPUB 记 CFI）
"""

import html
import json
import mimetypes
import os
import posixpath
import re
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

from .config import Config  # noqa: F401  (类型提示用途)
from .library import (
    Library, LibraryError, book_id, display_name, display_rel, title_from_path,
)
from .prepare import PrepareError, prepared_epub
from .store import Store


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".epub": "application/epub+zip",
    ".txt": "text/plain; charset=utf-8",
    ".mobi": "application/x-mobipocket-ebook",
    ".azw3": "application/vnd.amazon.ebook",
    ".azw": "application/vnd.amazon.ebook",
    ".prc": "application/x-mobipocket-ebook",
}

KIND_LABELS = {
    ".pdf": "PDF",
    ".epub": "EPUB",
    ".txt": "TXT",
    ".mobi": "MOBI",
    ".azw3": "AZW3",
    ".azw": "AZW",
    ".prc": "PRC",
}


class HttpError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


class App(object):
    def __init__(self, config):
        self.config = config
        self.reader = config.reader
        self.static_dir = os.path.join(BASE_DIR, "static")

        library_config = config.get("library", {})
        self.library = Library(
            config.get("roots", []),
            library_config.get("extensions", []),
            skip_hidden=library_config.get("skip_hidden", True),
            skip_names=library_config.get("skip_names", []),
        )
        self.store = Store(config.path(config.get("progress.db")))

    # ------------------------------------------------------------------ 路由

    def handle(self, handler):
        parsed = urlparse(handler.path)
        route = parsed.path
        query = parse_qs(
            parsed.query, keep_blank_values=True, errors="surrogateescape",
        )
        try:
            if handler.command == "POST":
                if route == "/api/progress":
                    self._api_progress_post(handler, query)
                else:
                    raise HttpError(405, "不支持这个请求")
                return

            if route == "/":
                self._home(handler)
            elif route == "/browse":
                self._browse(handler, query)
            elif route == "/read":
                self._read(handler, query)
            elif route == "/asset":
                self._asset(handler, query)
            elif route == "/epub":
                self._epub(handler, query)
            elif route == "/api/prepare":
                self._api_prepare(handler, query)
            elif route == "/api/progress":
                self._api_progress_get(handler, query)
            elif route.startswith("/static/"):
                self._static(handler, route[len("/static/"):])
            elif route == "/favicon.ico":
                handler.send_empty(204)
            elif route == "/health":
                handler.send_text("ok")
            else:
                raise HttpError(404, "页面不存在")
        except HttpError as exc:
            if route.startswith("/api/"):
                handler.send_json(
                    {"ok": False, "error": exc.message}, status=exc.status,
                )
            else:
                self._error_page(handler, exc.status, exc.message)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            try:
                if route.startswith("/api/"):
                    handler.send_json(
                        {"ok": False, "error": "服务器内部错误"},
                        status=500,
                    )
                else:
                    self._error_page(
                        handler, 500, "服务器内部错误，请查看服务日志。",
                    )
            except (BrokenPipeError, ConnectionResetError):
                pass

    # ------------------------------------------------------------------ 首页

    def _home(self, handler):
        roots = self.library.available_roots
        recent = self.store.recent(
            int(self.config.get("progress.recent_limit", 8))
        )
        host = handler.headers.get("Host") or "树莓派地址"

        parts = [
            self._head("Web 书架"),
            '<body><div class="wrap">',
            '<header class="site"><h1>Web 书架</h1>'
            '<span class="sub">PDF.js · EPUB.js</span></header>',
        ]

        if recent:
            parts.append('<h2 class="section">继续阅读</h2><ul class="recent">')
            for item in recent:
                parts.append(
                    '<li><a href="%s"><span class="meta">%s</span>'
                    '<span class="name">%s</span></a></li>'
                    % (
                        html.escape(self._url("/read", book=item["id"])),
                        html.escape(self._progress_text(item)),
                        html.escape(title_from_path(item["path"])),
                    )
                )
            parts.append("</ul>")

        parts.append('<h2 class="section">书库</h2>')
        if roots:
            parts.append('<ul class="roots">')
            for root in roots:
                parts.append(
                    '<li><a href="%s"><span class="root-name">%s</span>'
                    '<span class="arrow">›</span></a></li>'
                    % (
                        html.escape(self._url("/browse", root=root["index"])),
                        html.escape(root["name"]),
                    )
                )
            parts.append("</ul>")
        else:
            configured = self.config.get("roots", [])
            parts.append('<div class="error">没有可用的书库根目录。请检查 config.json 中的 roots：')
            if configured:
                parts.append("<br>")
                for item in configured:
                    parts.append("%s → %s<br>" % (
                        html.escape(item["name"]), html.escape(item["path"]),
                    ))
            else:
                parts.append("<br>roots 目前为空。")
            parts.append("</div>")

        parts.append(
            '<footer class="foot">访问地址：<b>http://%s/</b><br>'
            "阅读进度保存在服务器上，换浏览器或换设备打开同一本书都会回到上次位置。"
            "</footer></div></body></html>" % html.escape(host)
        )
        handler.send_html(200, "".join(parts))

    # ------------------------------------------------------------------ 浏览

    def _browse(self, handler, query):
        root_index = self._int_param(query, "root", 0)
        rel = self._param(query, "path", "")
        try:
            data = self.library.browse(root_index, rel)
        except LibraryError as exc:
            raise HttpError(404, str(exc))

        root = data["root"]
        rel_text = display_rel(data["rel"])
        title = root["name"] + (" / " + rel_text if rel_text else "")
        parts = [
            self._head(title),
            '<body><div class="wrap">',
            '<header class="site topbar"><a class="back" href="/">书架</a>'
            '<span class="sub">%s</span></header>' % html.escape(root["name"]),
            '<h1 class="dir-title">%s</h1>' % html.escape(root["name"]),
            '<div class="crumbs"><a href="%s">%s</a>'
            % (
                html.escape(self._url("/browse", root=root_index)),
                html.escape(root["name"]),
            ),
        ]
        if data["rel"]:
            prefix = []
            for part in data["rel"].split("/"):
                prefix.append(part)
                parts.append('<span class="sep">/</span><a href="%s">%s</a>' % (
                    html.escape(self._url(
                        "/browse", root=root_index, path="/".join(prefix),
                    )),
                    html.escape(display_name(part)),
                ))
        parts.append("</div>")

        parts.append('<ul class="files">')
        if data["parent"] is not None:
            parts.append(
                '<li><a class="up" href="%s">../ 上一级</a></li>'
                % html.escape(self._url(
                    "/browse", root=root_index, path=data["parent"],
                ))
            )
        for item in data["entries"]:
            if item["type"] == "dir":
                parts.append(
                    '<li><a class="dir" href="%s">'
                    '<span class="tag folder">DIR</span>'
                    '<span class="name">%s/</span>'
                    '<span class="meta">%s</span></a></li>'
                    % (
                        html.escape(self._url(
                            "/browse", root=root_index, path=item["rel"],
                        )),
                        html.escape(item["name"]),
                        html.escape(item.get("time_text") or ""),
                    )
                )
            else:
                extension = item.get("ext") or ""
                meta = item.get("size_text") or ""
                if item.get("time_text"):
                    meta = (meta + " · " if meta else "") + item["time_text"]
                parts.append(
                    '<li><a class="file" href="%s">'
                    '<span class="tag">%s</span>'
                    '<span class="name">%s</span>'
                    '<span class="meta">%s</span></a></li>'
                    % (
                        html.escape(self._url(
                            "/read", root=root_index, path=item["rel"],
                        )),
                        html.escape(KIND_LABELS.get(extension, "FILE")),
                        html.escape(item["name"]),
                        html.escape(meta),
                    )
                )
        parts.append("</ul>")

        if data["empty"]:
            parts.append('<div class="note">这个目录里没有可显示的电子书。</div>')
        parts.append(
            '<footer class="foot">文件按最近修改时间排序，最新的在最上面。'
            "</footer></div></body></html>"
        )
        handler.send_html(200, "".join(parts))

    # ------------------------------------------------------------------ 阅读

    def _read(self, handler, query):
        book = self._load_book(query)
        kind = "pdf" if book["path"].lower().endswith(".pdf") else "epub"

        try:
            stat = os.stat(book["path"])
            self.store.ensure_book(
                book["id"], book["path"], title_from_path(book["path"]),
                stat.st_size, stat.st_mtime,
            )
        except OSError as exc:
            raise HttpError(404, "无法读取文件：%s" % exc)

        progress = self.store.get_progress(book["id"]) or {}
        if kind == "pdf":
            total = max(1, int(progress.get("total") or 0))
            page = int(progress.get("page") or 1)
            if total:
                page = min(max(page, 1), total)
            progress = {
                "page": page,
                "total": total,
                "percent": float(progress.get("percent") or 0),
            }
            file_url = self._url("/asset", book=book["id"])
            prepare_url = ""
            download_url = self._url("/asset", book=book["id"], download=1)
        else:
            progress = {
                "page": 0,
                "total": 0,
                "percent": float(progress.get("percent") or 0),
                "locator": str(progress.get("locator") or ""),
            }
            file_url = ""
            prepare_url = self._url("/api/prepare", book=book["id"])
            download_url = self._url("/epub", book=book["id"], download=1)

        root, rel = self.library.locate(book["path"])
        if root is not None:
            parent = posixpath.dirname(rel) if rel else ""
            back_url = self._url("/browse", root=root["index"], path=parent)
        else:
            back_url = "/"

        data = {
            "book": book["id"],
            "kind": kind,
            "title": book["title"],
            "fileUrl": file_url,
            "prepareUrl": prepare_url,
            "progressUrl": self._url("/api/progress", book=book["id"]),
            "progress": progress,
            "fontSize": int(self.reader.get("epub_font_size", 100)),
        }
        payload = json.dumps(data, ensure_ascii=True).replace("</", "<\\/")

        background = str(self.reader.get("background", "#f3efe6"))
        foreground = str(self.reader.get("foreground", "#1b1b1b"))
        is_pdf = kind == "pdf"
        parts = [
            self._reader_head(
                book["title"],
                "<style>:root{--page-bg:%s;--page-fg:%s}</style>"
                % (html.escape(background), html.escape(foreground)),
            ),
            '<body class="reader kind-%s" data-kind="%s">' % (kind, kind),
            '<header class="bar">',
            '<a class="icon back" href="%s" title="返回书架">&#8249;</a>'
            % html.escape(back_url),
            '<div class="ttl" title="%s">%s</div>'
            % (html.escape(book["title"]), html.escape(book["title"])),
            '<a class="icon dl" href="%s" title="下载原文件">&#8681;</a>'
            % html.escape(download_url),
            '<div class="ctl">',
            '<button type="button" class="btn" id="prev">&#8249; 上一页</button>',
            '<span class="pos" id="pos">',
        ]
        if is_pdf:
            parts.append(
                '第 <input id="page-input" class="page-input" inputmode="numeric" '
                'value="%d" autocomplete="off" aria-label="页码"> / '
                '<span id="page-total">?</span> 页'
                % int(progress.get("page") or 1)
            )
        else:
            parts.append('<span id="percent">%d%%</span>' % int(round(
                float(progress.get("percent") or 0)
            )))
        parts.append('</span>')
        parts.append(
            '<button type="button" class="btn" id="next">下一页 &#8250;</button>'
        )
        if is_pdf:
            parts.append(
                '<span class="zoom-tools">'
                '<button type="button" class="btn" id="zoom-out" '
                'title="缩小页面">&#8722;</button>'
                '<button type="button" class="btn" id="zoom-in" '
                'title="放大页面">&#43;</button></span>'
            )
        if not is_pdf:
            parts.append(
                '<button type="button" class="btn only-epub" id="toc-btn" '
                'hidden>目录</button>'
                '<span class="font-tools only-epub" hidden>'
                '<button type="button" class="btn" id="font-minus" '
                'title="缩小字号">A&#8722;</button>'
                '<button type="button" class="btn" id="font-plus" '
                'title="放大字号">A+</button></span>'
            )
        parts.append("</div></header>")
        parts.append('<main id="viewer">')
        if is_pdf:
            parts.append('<div id="pdf-scroll" class="pdf-scroll"></div>')
        else:
            parts.append(
                '<div id="epub-frame" class="epub-frame">'
                '<div id="epub-view"></div></div>'
            )
        parts.append(
            '<div id="overlay" class="overlay">'
            '<div class="spinner"></div>'
            '<p id="overlay-text">正在加载…</p>'
            '<button type="button" class="btn retry" id="retry" hidden>重新加载</button>'
            "</div>"
        )
        if not is_pdf:
            parts.append(
                '<aside id="toc-panel" class="toc-panel" hidden>'
                '<div class="toc-head"><span>目录</span>'
                '<button type="button" class="toc-close" id="toc-close" '
                'aria-label="关闭">&times;</button></div>'
                '<div id="toc-list" class="toc-list"></div></aside>'
                '<div id="toc-backdrop" class="toc-backdrop" hidden></div>'
            )
        parts.append("</main>")
        parts.append(
            '<script id="reader-data" type="application/json">%s</script>'
            % payload
        )
        if is_pdf:
            parts.append(
                '<script src="/static/vendor/pdf.min.js"></script>'
            )
        else:
            parts.append(
                '<script src="/static/vendor/jszip.min.js"></script>'
                '<script src="/static/vendor/epub.min.js"></script>'
            )
        parts.append('<script src="/static/reader.js"></script>')
        parts.append("</body></html>")
        handler.send_html(200, "".join(parts))

    def _reader_head(self, title, extra=""):
        return (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head>"
            '<meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1, '
            'maximum-scale=3">'
            '<meta name="theme-color" content="#2b2b2b">'
            "<title>%s</title>"
            '<link rel="stylesheet" href="/static/reader.css">'
            "%s</head>" % (html.escape(title), extra)
        )

    # ------------------------------------------------------------------ 文件

    def _asset(self, handler, query):
        book = self._load_book(query)
        extension = os.path.splitext(book["path"])[1].lower()
        content_type = CONTENT_TYPES.get(extension, "application/octet-stream")
        self._serve_file(
            handler, book["path"], content_type, name=book["title"],
            download=self._param(query, "download", "") in ("1", "true", "yes"),
        )

    def _epub(self, handler, query):
        book = self._load_book(query)
        try:
            path = prepared_epub(self.config, book)
        except PrepareError as exc:
            raise HttpError(500, str(exc))
        except OSError as exc:
            raise HttpError(500, "读取文件失败：%s" % exc)
        self._serve_file(
            handler, path, "application/epub+zip", name=book["title"],
            download=self._param(query, "download", "") in ("1", "true", "yes"),
        )

    def _serve_file(self, handler, path, content_type, name=None, download=False):
        try:
            stat = os.stat(path)
        except OSError as exc:
            raise HttpError(404, "文件不存在：%s" % exc)
        size = stat.st_size
        etag = '"%x-%x"' % (int(stat.st_mtime), size)
        if handler.headers.get("If-None-Match") == etag and not handler.headers.get("Range"):
            handler.send_response(304)
            handler.send_header("ETag", etag)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return

        start = 0
        end = size - 1
        status = 200
        range_header = handler.headers.get("Range") or ""
        if range_header.startswith("bytes="):
            spec = range_header[len("bytes="):].split(",")[0].strip()
            try:
                first, _, last = spec.partition("-")
                if not first:
                    suffix = int(last)
                    if suffix <= 0:
                        raise ValueError
                    start = max(0, size - suffix)
                else:
                    start = int(first)
                    end = int(last) if last else size - 1
                if start >= size:
                    handler.send_response(416)
                    handler.send_header("Content-Range", "bytes */%d" % size)
                    handler.send_header("Content-Length", "0")
                    handler.end_headers()
                    return
                end = min(end, size - 1)
                if end < start:
                    raise ValueError
                status = 206
            except ValueError:
                start, end, status = 0, size - 1, 200

        length = max(0, end - start + 1)
        filename = quote(name or title_from_path(path), safe="")
        disposition = "attachment" if download else "inline"
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(length))
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("ETag", etag)
        handler.send_header(
            "Last-Modified", time.strftime(
                "%a, %d %b %Y %H:%M:%S GMT", time.gmtime(stat.st_mtime),
            ),
        )
        handler.send_header(
            "Content-Disposition",
            "%s; filename*=UTF-8''%s" % (disposition, filename),
        )
        handler.send_header("Cache-Control", "private, max-age=0, must-revalidate")
        handler.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            handler.send_header(
                "Content-Range", "bytes %d-%d/%d" % (start, end, size),
            )
        handler.end_headers()
        if handler.command == "HEAD":
            return

        try:
            with open(path, "rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(65536, remaining))
                    if not chunk:
                        break
                    handler.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ------------------------------------------------------------------ API

    def _api_prepare(self, handler, query):
        book = self._load_book(query)
        try:
            prepared_epub(self.config, book)
        except PrepareError as exc:
            handler.send_json({"ok": False, "error": str(exc)}, status=500)
            return
        except OSError as exc:
            handler.send_json(
                {"ok": False, "error": "读取文件失败：%s" % exc}, status=500,
            )
            return
        handler.send_json({
            "ok": True,
            "url": self._url("/epub", book=book["id"]),
            "kind": "epub",
        })

    def _api_progress_get(self, handler, query):
        bid = self._param(query, "book", "").strip()
        if not re.match(r"^[0-9a-f]{16}$", bid):
            raise HttpError(400, "书号不合法")
        progress = self.store.get_progress(bid)
        if not progress:
            handler.send_json({"ok": True, "progress": None})
            return
        handler.send_json({"ok": True, "progress": progress})

    def _api_progress_post(self, handler, query):
        try:
            length = int(handler.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            raise HttpError(400, "请求内容不合法")
        raw = handler.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "JSON 解析失败")
        if not isinstance(payload, dict):
            raise HttpError(400, "请求内容不合法")

        bid = str(payload.get("book") or "").strip()
        if not re.match(r"^[0-9a-f]{16}$", bid):
            raise HttpError(400, "书号不合法")
        book = self.store.get_book(bid)
        if not book or not self.library.contains_book(book["path"]):
            raise HttpError(404, "书籍不存在")
        kind = str(payload.get("kind") or "")
        if kind not in ("pdf", "epub"):
            raise HttpError(400, "阅读器类型不合法")
        try:
            page = int(payload.get("page") or 0)
            total = int(payload.get("total") or 0)
            percent = float(payload.get("percent") or 0)
        except (TypeError, ValueError):
            raise HttpError(400, "进度数值不合法")
        page = max(0, min(page, 10000000))
        total = max(0, min(total, 10000000))
        percent = max(0.0, min(percent, 100.0))
        locator = str(payload.get("locator") or "")[:4000]

        self.store.save_progress(bid, kind, page, total, percent, locator)
        handler.send_json({"ok": True})

    # ------------------------------------------------------------------ 静态

    def _static(self, handler, rel):
        rel = unquote(rel, errors="surrogateescape")
        rel = rel.replace("\\", "/").lstrip("/")
        parts = [part for part in rel.split("/") if part and part != "."]
        if not parts or any(part == ".." for part in parts):
            raise HttpError(404, "文件不存在")
        path = os.path.realpath(os.path.join(self.static_dir, *parts))
        if not path.startswith(os.path.realpath(self.static_dir) + os.sep):
            raise HttpError(404, "文件不存在")
        if not os.path.isfile(path):
            raise HttpError(404, "文件不存在")

        try:
            stat = os.stat(path)
        except OSError:
            raise HttpError(404, "文件不存在")
        etag = '"%x-%x"' % (int(stat.st_mtime), stat.st_size)
        if handler.headers.get("If-None-Match") == etag:
            handler.send_response(304)
            handler.send_header("ETag", etag)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return

        content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript", "application/json",
        ):
            content_type += "; charset=utf-8"
        cache = "public, max-age=604800" if parts[0] == "vendor" else "no-cache"
        with open(path, "rb") as handle:
            data = handle.read()
        handler.send_bytes(
            data, content_type, status=200, cache=cache, etag=etag,
        )

    # ------------------------------------------------------------------ 工具

    def _progress_text(self, item):
        kind = item.get("kind") or ""
        percent = float(item.get("percent") or 0)
        page = int(item.get("page") or 0)
        total = int(item.get("total") or 0)
        if kind == "pdf" and total:
            page = min(max(page, 1), total)
            percent = max(percent, page * 100.0 / total)
            return "第 %d/%d 页 · %d%%" % (page, total, int(round(percent)))
        if percent > 0:
            return "%d%%" % int(round(percent))
        return "继续阅读"

    def _load_book(self, query):
        bid = self._param(query, "book", "").strip()
        if bid:
            if not re.match(r"^[0-9a-f]{16}$", bid):
                raise HttpError(404, "书籍不存在")
            book = self.store.get_book(bid)
            if not book:
                raise HttpError(404, "书籍不存在，请从书架重新打开")
            if not self.library.contains_book(book["path"]):
                raise HttpError(
                    404, "文件不存在或已不在配置的书库目录中：%s" % book["path"],
                )
            book["title"] = title_from_path(book["path"])
            return book

        root_index = self._int_param(query, "root", 0)
        rel = self._param(query, "path", "")
        try:
            path, _rel_path, _root = self.library.resolve_book(root_index, rel)
        except LibraryError as exc:
            raise HttpError(404, str(exc))
        try:
            stat = os.stat(path)
        except OSError as exc:
            raise HttpError(404, "无法读取文件：%s" % exc)
        bid = book_id(path)
        book = self.store.ensure_book(
            bid, path, title_from_path(path), stat.st_size, stat.st_mtime,
        )
        if not book:
            raise HttpError(500, "无法登记书籍")
        book["title"] = title_from_path(path)
        return book

    def _error_page(self, handler, status, message):
        parts = [
            self._head("出错了"),
            '<body><div class="wrap narrow">',
            '<header class="site topbar"><a class="back" href="/">书架</a>'
            '<span class="sub">错误</span></header>',
            "<h1>无法打开</h1>",
            '<div class="error">%s</div>' % html.escape(str(message)),
            '<p><a class="button" href="/">返回书架</a></p>',
            "</div></body></html>",
        ]
        handler.send_html(status, "".join(parts))

    def _head(self, title):
        return (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head>"
            '<meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>%s</title>"
            '<link rel="stylesheet" href="/static/site.css">'
            "</head>" % html.escape(title)
        )

    def _param(self, query, name, default=""):
        values = query.get(name)
        if not values:
            return default
        return values[0]

    def _int_param(self, query, name, default=0):
        try:
            return int(self._param(query, name, str(default)))
        except (TypeError, ValueError):
            return default

    def _url(self, route, **params):
        pairs = [(key, value) for key, value in params.items() if value is not None]
        return route + (
            "?" + urlencode(pairs, errors="surrogateescape") if pairs else ""
        )


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WebReading/1.0"
    app = None

    def do_GET(self):
        self.app.handle(self)

    def do_HEAD(self):
        self.app.handle(self)

    def do_POST(self):
        self.app.handle(self)

    def _start(self, status, content_type, length, cache="no-cache", etag=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        if etag:
            self.send_header("ETag", etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

    def send_html(self, status, body):
        # 兜底：任何意外的代理字符都不该让页面 500
        data = body.encode("utf-8", "replace")
        self._start(status, "text/html; charset=utf-8", len(data))
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_json(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self._start(status, "application/json; charset=utf-8", len(data))
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_text(self, text, status=200):
        data = text.encode("utf-8", "replace")
        self._start(status, "text/plain; charset=utf-8", len(data), cache="no-store")
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_bytes(self, data, content_type, status=200, cache="no-cache", etag=None):
        self._start(status, content_type, len(data), cache=cache, etag=etag)
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_empty(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write(
            "[%s] %s\n" % (self.log_date_time_string(), fmt % args)
        )

    def finish(self):
        try:
            BaseHTTPRequestHandler.finish(self)
        except (BrokenPipeError, ConnectionResetError):
            pass


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """浏览器关标签页时会直接断开连接，这类错误不用打印整段 traceback。"""

    daemon_threads = True
    request_queue_size = 32

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError,
                            ConnectionAbortedError)):
            return
        ThreadingHTTPServer.handle_error(self, request, client_address)


def make_server(config):
    app = App(config)
    handler = type("WebReadingHandler", (_Handler,), {"app": app})
    server = QuietThreadingHTTPServer(
        (str(config.get("server.host")), int(config.get("server.port"))),
        handler,
    )
    return server, app
