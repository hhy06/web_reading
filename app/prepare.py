# -*- coding: utf-8 -*-
"""把非 EPUB 的电子书准备成 EPUB，供 EPUB.js 阅读。

* .epub           直接使用原文件
* .txt            用标准库生成一个简单的 EPUB
* .mobi/.azw3/... 调用 calibre 的 ebook-convert 转换
结果按文件大小和修改时间缓存，源文件变了会自动重新生成。
"""

import os
import shutil
import subprocess
import tempfile
import threading
import uuid
import zipfile
from xml.sax.saxutils import escape

from .library import display_name


class PrepareError(Exception):
    pass


_locks = {}
_locks_guard = threading.Lock()


def _lock_for(key):
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


def _decode_text(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings = ("utf-16", "utf-8-sig", "utf-8", "gb18030")
    else:
        encodings = ("utf-8-sig", "utf-8", "gb18030")
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _split_long(text, limit=4000):
    if len(text) <= limit:
        return [text]
    return [text[index:index + limit] for index in range(0, len(text), limit)]


def _chapters(text, limit=24000):
    """按段落聚合成若干章，避免单个 XHTML 太大。"""
    chapters = []
    current = []
    size = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        for piece in _split_long(line):
            current.append(piece)
            size += len(piece)
        if size >= limit:
            chapters.append(current)
            current = []
            size = 0
    if current or not chapters:
        chapters.append(current)
    return chapters


def _container_xml():
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )


def _chapter_xhtml(title, paragraphs):
    body = "".join(
        "<p>%s</p>" % escape(text) for text in paragraphs
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xml:lang="zh-CN" lang="zh-CN">\n'
        "<head><meta charset=\"utf-8\"/><title>%s</title>"
        '<link rel="stylesheet" type="text/css" href="../style.css"/></head>\n'
        "<body><section>%s</section></body></html>\n"
        % (escape(title), body)
    )


def _nav_xhtml(title, chapter_titles):
    items = "".join(
        '<li><a href="text/chapter%d.xhtml">%s</a></li>'
        % (index + 1, escape(name))
        for index, name in enumerate(chapter_titles)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" '
        'xml:lang="zh-CN" lang="zh-CN">\n'
        "<head><meta charset=\"utf-8\"/><title>%s</title></head>\n"
        '<body><nav epub:type="toc" id="toc"><h1>目录</h1><ol>%s</ol>'
        "</nav></body></html>\n"
        % (escape(title), items)
    )


def _content_opf(title, chapter_titles):
    manifest = [
        '<item id="nav" href="nav.xhtml" '
        'media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
    ]
    spine = []
    for index in range(len(chapter_titles)):
        manifest.append(
            '<item id="c%d" href="text/chapter%d.xhtml" '
            'media-type="application/xhtml+xml"/>' % (index + 1, index + 1)
        )
        spine.append('<itemref idref="c%d"/>' % (index + 1))
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        '    <dc:identifier id="bookid">urn:uuid:%s</dc:identifier>\n'
        "    <dc:title>%s</dc:title>\n"
        "    <dc:language>zh-CN</dc:language>\n"
        '    <meta property="dcterms:modified">2020-01-01T00:00:00Z</meta>\n'
        "  </metadata>\n"
        "  <manifest>%s</manifest>\n"
        "  <spine>%s</spine>\n"
        "</package>\n"
        % (uuid.uuid4(), escape(title), "".join(manifest), "".join(spine))
    )


TXT_CSS = (
    "html, body { margin: 0; padding: 0; }\n"
    "body { line-height: 1.7; }\n"
    "p { margin: 0.55em 0; text-indent: 2em; }\n"
)


def text_to_epub(source_path, target_path, title):
    with open(source_path, "rb") as handle:
        raw = handle.read()
    text = _decode_text(raw).replace("\r\n", "\n").replace("\r", "\n")
    chapters = _chapters(text)
    chapter_titles = [
        "第 %d 部分" % (index + 1) if len(chapters) > 1 else "正文"
        for index in range(len(chapters))
    ]

    with zipfile.ZipFile(target_path, "w") as archive:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        archive.writestr(info, "application/epub+zip")

        def add(name, content):
            archive.writestr(
                name, content.encode("utf-8"),
                compress_type=zipfile.ZIP_DEFLATED,
            )

        add("META-INF/container.xml", _container_xml())
        add("OEBPS/content.opf", _content_opf(title, chapter_titles))
        add("OEBPS/nav.xhtml", _nav_xhtml(title, chapter_titles))
        add("OEBPS/style.css", TXT_CSS)
        for index, paragraphs in enumerate(chapters):
            add(
                "OEBPS/text/chapter%d.xhtml" % (index + 1),
                _chapter_xhtml(chapter_titles[index], paragraphs),
            )


def _find_ebook_convert(config):
    configured = str(config.get("cache.ebook_convert", "ebook-convert"))
    if os.path.isabs(configured):
        if os.path.isfile(configured) and os.access(configured, os.X_OK):
            return configured
    else:
        found = shutil.which(configured)
        if found:
            return found
    raise PrepareError(
        "未找到 ebook-convert（calibre），无法转换 mobi / azw3，"
        "请安装 calibre 或改用 EPUB / TXT。"
    )


def _convert_with_calibre(config, source_path, target_path, work_dir):
    ebook_convert = _find_ebook_convert(config)
    timeout = int(config.get("cache.convert_timeout", 300))

    # calibre 对非 UTF-8 文件名支持不好，先复制成 ASCII 临时文件名
    suffix = os.path.splitext(source_path)[1].lower() or ".bin"
    handle, copy_path = tempfile.mkstemp(suffix=suffix, dir=work_dir)
    os.close(handle)
    try:
        shutil.copyfile(source_path, copy_path)
        environment = dict(os.environ)
        environment.setdefault("HOME", os.path.expanduser("~"))
        process = subprocess.run(
            [ebook_convert, copy_path, target_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, env=environment,
        )
    except subprocess.TimeoutExpired:
        raise PrepareError("转换超时（超过 %d 秒）" % timeout)
    finally:
        try:
            os.remove(copy_path)
        except OSError:
            pass

    if process.returncode != 0 or not os.path.isfile(target_path):
        detail = (process.stderr or b"").decode("utf-8", "replace").strip()
        if not detail:
            detail = (process.stdout or b"").decode("utf-8", "replace").strip()
        raise PrepareError(
            "转换失败：%s" % (detail[-600:] if detail else "ebook-convert 返回错误")
        )
    if os.path.getsize(target_path) <= 0:
        raise PrepareError("转换失败：生成的文件是空的")


def looks_like_epub(path):
    """粗检一下文件是不是能打开的 EPUB，避免把空文件或坏文件交给 EPUB.js。"""
    try:
        if os.path.getsize(path) <= 0:
            return False
        with zipfile.ZipFile(path) as archive:
            return "META-INF/container.xml" in archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def prepared_epub(config, book):
    """返回可以直接交给 EPUB.js 的 .epub 路径。"""
    path = book["path"]
    extension = os.path.splitext(path)[1].lower()
    if extension == ".epub":
        if not looks_like_epub(path):
            raise PrepareError(
                "EPUB 文件是空的或者已经损坏，无法打开。"
            )
        return path

    cache_root = os.path.join(config.path(config.get("cache.dir")), "books")
    os.makedirs(cache_root, exist_ok=True)
    stat = os.stat(path)
    key = "%s-%d-%d" % (book["id"], stat.st_size, int(stat.st_mtime))
    target = os.path.join(cache_root, key + ".epub")

    if os.path.isfile(target) and os.path.getsize(target) > 0:
        return target

    with _lock_for(book["id"]):
        if os.path.isfile(target) and os.path.getsize(target) > 0:
            return target

        handle, temporary = tempfile.mkstemp(
            suffix=".epub", dir=cache_root,
        )
        os.close(handle)
        try:
            if extension == ".txt":
                text_to_epub(path, temporary, display_name(book["title"]))
            elif extension in (".mobi", ".azw3", ".azw", ".prc"):
                _convert_with_calibre(config, path, temporary, cache_root)
            else:
                raise PrepareError("不支持的格式：%s" % (extension or "未知"))
            os.replace(temporary, target)
        except Exception:
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise

    return target
