# Web 阅读站（树莓派 8474）

面向普通电脑 / 平板 / 手机浏览器的在线阅读服务：

- 像文件管理器一样浏览书库，文件夹和文件按最近修改时间倒序排列
- **PDF** 用 [PDF.js](https://mozilla.github.io/pdf.js/) 连续滚动阅读，按屏宽自适应，可点 `− / ＋` 缩放
- **EPUB** 用 [EPUB.js](https://github.com/futurepress/epub.js/) 分页阅读，支持目录、字号调整、滑动翻页
- **TXT / MOBI / AZW3** 在服务器上自动转成 EPUB 后交给 EPUB.js（TXT 用标准库生成，MOBI/AZW3 调用 calibre）
- 阅读进度存在树莓派 SQLite 里：PDF 记页码，EPUB 记 CFI，换浏览器也会回到上次位置
- 布局自适应，手机、平板、桌面都能用
- 纯 Python 标准库，无 pip 依赖

## 目录结构

```
run.py                  入口
config.json             树莓派上的配置
config.dev.json         本地开发配置（用 samples/）
app/config.py           配置合并与校验
app/library.py          目录浏览、排序、路径安全
app/store.py            SQLite：书籍索引 + 阅读进度
app/prepare.py          TXT -> EPUB、mobi/azw3 -> EPUB（calibre）
app/web.py              HTTP 路由、页面、文件/Range、进度 API
static/site.css         书架与目录页样式
static/reader.css       阅读器样式
static/reader.js        PDF.js / EPUB.js 阅读器逻辑
static/vendor/          PDF.js、EPUB.js、JSZip、cmaps、标准字体（全部本地提供）
samples/                本地测试用电子书
deploy/                 systemd unit 与部署脚本
tools/                  示例 PDF 生成、冒烟测试（自动从书库里挑书）
```

## 配置

`config.json`：

```json
{
  "server": { "host": "0.0.0.0", "port": 8474 },
  "roots": [
    { "name": "书库", "path": "/home/pi/Downloads/wsj" }
  ],
  "reader": {
    "background": "#f3efe6",
    "foreground": "#1b1b1b",
    "epub_font_size": 100
  },
  "cache": {
    "dir": "data/cache",
    "ebook_convert": "ebook-convert",
    "convert_timeout": 300
  },
  "progress": { "db": "data/progress.db", "recent_limit": 8 }
}
```

- `roots[].path` 相对路径按 `config.json` 所在目录解析，不存在的目录会被忽略
- `reader.epub_font_size` 是 EPUB 初始字号百分比（100 = 书里原来的字号）
- TXT/MOBI/AZW3 转换结果缓存在 `data/cache/books/`，源文件大小或修改时间变化会自动重建
- 修改 `reader` 配色或字号后重启服务生效

## 本地开发

```powershell
cd D:\hhy\workbench\py\web_reading
python run.py --config config.dev.json
# 浏览器打开 http://127.0.0.1:8474/
```

冒烟测试（需要先启动上面的本地服务）：

```powershell
python tools\smoke_test.py http://127.0.0.1:8474
```

测试不写死书名，会自动浏览第一个书库，挑出能打开的 PDF / EPUB / TXT / MOBI 各一本；
书库里没有的格式会显示 `skip`。

## 部署到树莓派

前提：本机与树莓派都能通过 SSH 访问 GitHub 仓库 `git@github.com:hhy06/web_reading.git`。

Windows 与树莓派部署目录共用 GitHub 的 `master` 分支，生产 `config.json` 也在版本控制中；`data/` 被 `.gitignore` 忽略，拉取不会覆盖阅读进度和转换缓存。

在 Windows 修改后同步到树莓派：

```powershell
cd D:\hhy\workbench\py\web_reading
git add -A
git commit -m "说明改动"
git push origin master

ssh pi@192.168.1.99 "cd /home/pi/software/web_reading && git pull --ff-only origin master && sudo systemctl restart web-reading"
```

也可以使用一键部署脚本（要求本地和树莓派工作区都已提交且干净）：

```powershell
powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1
```

脚本会先推送 `master` 到 GitHub，再让树莓派 `git pull --ff-only`，安装 `deploy/web-reading.service`、`enable` 并重启 `web-reading`；不再使用 `scp` 覆盖文件。

在树莓派修改后同步回 Windows：

```bash
cd /home/pi/software/web_reading
git add -A
git commit -m "说明改动"
git push origin master
```

然后在 Windows 执行 `git pull --ff-only origin master`。生产配置以 `config.json` 为准；本地开发用 `config.dev.json`，不要把开发配置推到 `config.json`。

常用命令：

```bash
systemctl status web-reading
journalctl -u web-reading -f
sudo systemctl restart web-reading
```

访问：<http://192.168.1.99:8474/>

## 实现说明

### 离线资源

前端库全部放在 `static/vendor/`，由树莓派自己提供，页面里没有任何 CDN 链接：

| 文件 | 用途 | 大小 |
| --- | --- | --- |
| `pdf.min.js` / `pdf.worker.min.js` | PDF.js 3.11.174 主程序与 worker | 约 1.4 MB |
| `cmaps/`（169 个） | PDF 中日韩等 CID 字体映射，打开中文 PDF 时才会请求 | 约 1.1 MB |
| `standard_fonts/`（16 个） | PDF 标准 14 字体替代品 | 约 0.8 MB |
| `epub.min.js` | EPUB.js 0.3.93 | 约 0.2 MB |
| `jszip.min.js` | EPUB.js 解压依赖 | 约 0.1 MB |

所以只要能连上树莓派，即使这台机器完全不能上外网（或树莓派没连外网）也能正常阅读。
`tools/smoke_test.py` 会逐个请求这些文件，并检查页面里没有 `src="http…"` 之类的外部引用。

### 阅读操作

- 工具栏：上一页 / 下一页，PDF 可以直接输入页码；EPUB 显示百分比
- PDF：`−` / `＋` 调整页面缩放（手机上看报纸 PDF 时很有用），缩放比例记在浏览器本地
- EPUB：`目录` 打开侧栏跳章，`A−` / `A+` 调整字号；左右滑动或键盘方向键翻页
- 手机竖屏时工具栏自动折成两行，PDF 页面按屏宽铺满

### 阅读进度

- `POST /api/progress` 接收 JSON：`{book, kind, page, total, percent, locator}`
- PDF 的 `locator` 是页码；EPUB 的 `locator` 是 EPUB CFI
- 阅读页在滚动/翻页后 700ms 防抖保存，离开页面时用 `keepalive` 补发

### 文件访问与 Range

`/asset?book=<id>` 和 `/epub?book=<id>` 支持 HTTP Range（206），PDF.js 只会按需下载 PDF 的片段。
所有路径都会解析到真实路径并检查是否仍在配置的书库根目录内，符号链接不能指向书库外。

### 格式支持

| 格式 | 阅读方式 |
| --- | --- |
| PDF | PDF.js，连续滚动、按需渲染 |
| EPUB | EPUB.js，分页、目录、字号 |
| TXT | 服务器生成 EPUB（UTF-8 / GB18030 / UTF-16 自动识别） |
| MOBI / AZW3 / AZW / PRC | calibre `ebook-convert` 转 EPUB（首次打开较慢） |

扫描版 PDF 只能看到图片页，没有 OCR；DRM 加密的 EPUB 无法打开。
