# -*- coding: utf-8 -*-
"""配置加载：config.json 覆盖内置默认值。

服务需要兼容树莓派上的 Python 3.7，只使用标准库和 3.7 语法。
"""

import copy
import json
import os


DEFAULTS = {
    "server": {
        "host": "0.0.0.0",
        "port": 8474,
    },
    # 书库根目录。path 可以是绝对路径，也可以是相对 config.json 的路径。
    # 不存在的根目录会自动忽略。
    "roots": [],
    "library": {
        # 会出现在列表里的电子书后缀（不区分大小写）
        "extensions": [
            ".pdf", ".epub", ".txt", ".mobi", ".azw3", ".azw", ".prc",
        ],
        "skip_hidden": True,
        "skip_names": [
            "@eaDir", "__MACOSX", "System Volume Information", "$RECYCLE.BIN",
        ],
    },
    "reader": {
        # 阅读器界面配色（PDF.js 页面本身不受影响）
        "background": "#f3efe6",
        "foreground": "#1b1b1b",
        # EPUB 初始字号（百分比，100 = 书里原来的字号）
        "epub_font_size": 100,
    },
    "cache": {
        # 转换后的 EPUB 缓存目录
        "dir": "data/cache",
        # mobi / azw3 等格式用 calibre 的 ebook-convert 转成 EPUB
        "ebook_convert": "ebook-convert",
        # 单本书转换超时（秒）
        "convert_timeout": 300,
    },
    "progress": {
        "db": "data/progress.db",
        "recent_limit": 8,
    },
}


def _merge(base, override):
    """递归合并配置，override 优先。"""
    result = copy.deepcopy(base)
    if not isinstance(override, dict):
        return result
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


class Config(object):
    def __init__(self, data, base_dir, config_path):
        self.data = data
        self.base_dir = base_dir
        self.config_path = config_path

    def get(self, dotted, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def path(self, value):
        value = os.path.expanduser(str(value))
        if os.path.isabs(value):
            return os.path.normpath(value)
        return os.path.normpath(os.path.join(self.base_dir, value))

    @property
    def reader(self):
        return self.data.get("reader", {})


def _normalize_roots(raw_roots, base_dir):
    roots = []
    for index, item in enumerate(raw_roots or []):
        if isinstance(item, str):
            name = os.path.basename(item.rstrip("/\\")) or item
            path = item
        elif isinstance(item, dict):
            path = item.get("path") or item.get("dir")
            name = item.get("name") or (
                os.path.basename(str(path).rstrip("/\\")) if path else ""
            )
        else:
            continue
        if not path:
            continue
        path = os.path.expanduser(str(path))
        if not os.path.isabs(path):
            path = os.path.join(base_dir, path)
        path = os.path.normpath(path)
        roots.append({
            "index": index,
            "name": name or path,
            "path": path,
        })
    return roots


def load_config(config_path):
    config_path = os.path.abspath(config_path)
    base_dir = os.path.dirname(config_path)
    with open(config_path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)

    data = _merge(DEFAULTS, raw)
    data["roots"] = _normalize_roots(data.get("roots"), base_dir)

    # 简单的数值/端口校验，避免配置写错导致服务起不来时一头雾水
    try:
        port = int(data["server"]["port"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("server.port 必须是整数")
    if not (1 <= port <= 65535):
        raise ValueError("server.port 必须在 1-65535 之间")
    data["server"]["port"] = port

    try:
        data["reader"]["epub_font_size"] = int(
            data["reader"].get("epub_font_size", 100)
        )
    except (TypeError, ValueError):
        raise ValueError("reader.epub_font_size 必须是整数")

    data["cache"]["convert_timeout"] = int(data["cache"]["convert_timeout"])
    data["progress"]["recent_limit"] = int(data["progress"]["recent_limit"])

    return Config(data, base_dir, config_path)
