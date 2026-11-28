# Jable 托盘下载器

定时抓取 `jable.tv` 热门页（`/hot/`）第一页，自动下载其中**尚未下载过**的视频，直接输出 **MP4**，常驻右下角托盘。

**自带浏览器内核 + 自带 ffmpeg**：整个文件夹拷到任意 Windows 10/11 电脑即可运行，不需要装 Python、不需要装浏览器、不需要装 ffmpeg，也不依赖系统 Edge。

---

## 功能

- **托盘常驻**：关闭窗口不退出，缩到右下角托盘；托盘菜单可显示窗口、立即运行、暂停定时、打开目录、退出
- **定时运行**：每 N 小时自动跑一次（0.1 ~ 168，支持小数）
- **只抓榜单页**：默认只处理 `/hot/` 第 1 页（24 条）；「检测页数」可设为 N，抓取第 1~N 页去重后一起处理
- **多部并行**：可同时下载 1~8 部，减少取流空窗、压满带宽
- **乱序落盘**：分片谁先下完谁先写盘，慢分片不阻塞流水线；拼接时再按序号还原时间轴
- **CSV 去重**：`downloaded.csv` 记录 `文件名 / 视频链接 / 番号`，重复运行自动跳过
- **直接输出 MP4**：内置 ffmpeg 无损转封装（H.264 + AAC），转完自动删除临时 .ts
- **内置浏览器内核**：随包携带 chromium，用 headless 模式过 Cloudflare 挑战，不依赖系统浏览器
- **AES-128 解密**：m3u8 分片加密自动解密
- **断点续传**：分片级续传，中断后重跑不从头开始
- **连接池加速**：TLS 连接复用 + 滑动窗口并发，实测 15~26 MB/s

---

## 使用方法

1. 双击 `JableTrayDownloader.exe`
2. 首次运行默认：每 6 小时一次，输出到同目录 `downloads\`，记录到 `downloaded.csv`
3. 需要改的在界面里改完点「保存设置」
4. 点「立即运行一次」马上跑，不用等定时
5. 点右上角 × = 缩到托盘，程序继续按计划运行

### 命令行参数（可选）

```
JableTrayDownloader.exe              正常启动
JableTrayDownloader.exe --selftest   自检：探测浏览器 + 抓一页 + 解析，不下片
JableTrayDownloader.exe --once       无界面跑一轮完整任务后退出（适合放计划任务）
```

---

## CSV 格式

`downloaded.csv`（UTF-8 带 BOM，Excel 双击直接不乱码）：

| 文件名 | 视频链接 | 番号 |
|---|---|---|
| HMN-919 被弟弟發現了….mp4 | https://jable.tv/videos/hmn-919/ | HMN-919 |

判重同时看**番号**和**视频链接**，任一命中即跳过。

---

## 界面设置项

| 项 | 说明 |
|---|---|
| 每隔 N 小时 | 定时周期，支持小数（如 0.5 = 半小时） |
| 输出目录 | 视频保存位置，默认同目录 `downloads` |
| CSV 记录 | 已下载清单路径，默认同目录 `downloaded.csv`（填目录会自动用其下的 downloaded.csv） |
| 检测页数 | 抓取 `/hot/` 第 1 页到第 N 页，默认 1。设为 N 时每轮候选量约为 24×N 部 |
| 每部并发 | **单个视频**的分片下载线程数，默认 32，最高 128。总并发 = 本值 × 并行部数 |
| 并行下载 | 同时下载几部，1~8，默认 1 |
| 每次最多下载 | 0 = 不限（抓取范围内所有未下载的都下）；设 N 则每轮最多 N 部 |
| 代理 | 留空 = 自动读系统代理；`none` = 强制直连；也可填 `http://127.0.0.1:7897` |
| 浏览器 | 留空 = 自动探测（优先内置内核，其次系统 Edge/Chrome） |

---

## 下载速度

两个决定性优化：

1. **连接池复用**（urllib3）——初版每个分片都新建 TLS 连接，到境外 CDN 每次握手约 300ms，2000+ 分片时握手开销占了大头。改成连接池后同一 CDN 只握手几十次。
2. **高并发分片**——滑动窗口预取，内存占用固定（窗口 = 并发数 × 3），不会因 2000+ 分片爆内存。

本机实测（出口新加坡，48 并发）：

| 指标 | 优化前 | 优化后 |
|---|---|---|
| 瞬时速率 | 1.3 MB/s | **15 ~ 26 MB/s** |
| 单部 1.6GB（2184 片） | 约 20 分钟 | **1 分 48 秒** |
| 单部 1.1GB（1867 片） | — | **1 分 18 秒** |
| TS→MP4 转封装 | — | **4.7 秒 / 1.1GB** |

速率主要受你的代理带宽限制。想再快可把「分片并发」调到 64~96；若失败增多或速率反降，说明已到上限或触发 CDN 限速，调回 32~48。

### 多部并行实测

| 模式 | 总量 | 用时 | 平均 | 峰值 |
|---|---|---|---|---|
| 单部串行 ×2 | 2.6GB | 约 230s | 12.5 MB/s | 27 MB/s |
| **并行 2 部（每部 24 并发 → 总 48）** | 2.6GB | **209s** | 12.4 MB/s | **39.7 MB/s** |

结论：**并行不会突破带宽上限**（平均吞吐基本持平），但能省掉取流空窗（一部过 Cloudflare 时另一部继续下载），整体约快 10%，且峰值利用率更高。带宽吃不满时，并行比堆单部并发更有效。

> 注意：并行数超过实际带宽承受能力后，只是把同样的带宽切成更多份，不会更快。代理 150Mbps 左右时，2 部是比较划算的取值。

---

## 工作原理

```
[定时器] → 抓 /hot/ 第 1~N 页
              ↓  headless 浏览器（内置 chromium）过 Cloudflare
           解析列表（正则，见 app/parser.py）
              ↓  按番号/链接对 downloaded.csv 去重
           逐个取详情页 → 提取 var hlsUrl = '...'
              ↓
           m3u8 解析（AES-128 / 单码率或多码率）
              ↓  连接池 + 乱序落盘（谁先下完谁先写盘）
           分片解密 → 按序号拼接 → ffmpeg 无损转封装 MP4
              ↓
           写 CSV 记账 → 下一部
```

关键设计取舍：

| 问题 | 做法 | 原因 |
|---|---|---|
| 站点有 Cloudflare JS 挑战 | 调系统/内置 Chromium 的 `--headless=new --dump-dom`，UA 覆盖成真实 Chrome 并关掉 AutomationControlled | 纯 HTTP 拿不到页面；用真实浏览器内核最稳 |
| 2000+ 分片每个都新建 TLS 连接 | urllib3 连接池 | 到境外 CDN 每次握手约 300~400ms，占满时间 |
| 分片按序号顺序消费会被慢分片卡住 | 完成即落盘 + `as_completed` | 慢节点只影响自己，不阻塞流水线 |
| 多部并行时浏览器抢 profile | 每个工作线程固定分配独立 profile 目录 | 同一 profile 双实例会触发单例锁，直接取流失败 |
| m3u8 签名短时效（约 3 小时） | 一部一取流，不预取批量 URL | 过期后 CDN 返回 410 |
| CSV 写失败会漏账 | 写失败只告警，不判整部失败；开跑前预检可写 | 视频已产出却被判失败会导致下次重复下载 |

---

## 项目结构

```
app/
├── util.py          路径、日志、系统代理探测、文件名清洗等基础工具
├── config.py        配置读写（JSON，便携放在 exe 同级）
├── browser.py       浏览器探测 + headless 抓页面（过 Cloudflare、重试、profile 槽位）
├── parser.py        列表页 / 详情页解析（纯正则，尊重页面真实 DOM）
├── m3u8dl.py        m3u8 解析、连接池、分片并发、AES-128 解密、拼接、转封装
├── aes_fallback.py  纯 Python AES-128-CBC（pycryptodome 不可用时兜底）
├── store.py         CSV 记账与去重（按表头名定位列）
├── engine.py        任务编排：抓页 → 去重 → 并行下载 → 记账
└── gui.py           tkinter 界面 + pystray 托盘 + 定时调度
main.py              入口（GUI / --selftest / --once）
build.py             PyInstaller 打包 exe
build_release.py     组装发布目录（exe + ffmpeg + 内置内核）
fixtures/            页面快照样本，用于离线回归解析器
```

---

## 已知限制

- **必须能访问站点**：需要代理或可直连的网络环境；程序会自动读系统代理，也可手动指定。
- **依赖浏览器内核**：优先用随包 `browser/` 内的 chromium，其次系统 Edge/Chrome。三者都没有时无法取流。
- **榜单是滚动的**：`/hot/` 是「本周播放量」排序，每天变化；程序每轮重新抓取，不缓存历史榜单。
- **签名会过期**：m3u8 地址有效期约 3 小时，因此不做「先批量取 URL 再慢慢下」。
- **并发不是越大越好**：实测单部 32~48 并发已能跑满代理带宽；总并发超过 128 容易触发 CDN 限速或代理不稳（程序会提示）。
- **`--once` 模式没有单实例锁**：可以和 GUI 同时运行，但两者会写同一个 CSV，建议避免同时跑。

---

## 文件说明

发布目录结构：

```
JableTrayDownloader\
├─ JableTrayDownloader.exe   主程序（约 24MB）
├─ ffmpeg.exe                转 MP4（约 105MB，内置）
├─ browser\chrome-win64\     浏览器内核（约 436MB，内置）
├─ 使用说明.txt
└─ README.md
```

运行后在 exe 同级生成：

```
config.json          设置
downloaded.csv       已下载记录
downloads/           视频产物（MP4）
logs/                每日日志
browser_profile/     浏览器临时配置（可随时删）
work/                分片临时目录（下载完成后自动清理）
```

整个文件夹可以直接打包拷走，换电脑后配置和记录一起带走。

> 只拷 exe 也能跑：程序会自动回退到系统 Edge/Chrome，但没有内置 ffmpeg 时产物为 `.ts` 而不是 `.mp4`。

---

## 常见问题

**Q：提示「没有找到可用的浏览器」**
说明 `browser\` 目录没一起拷走，且系统也没有 Edge/Chrome。把整个文件夹拷全，或在设置里手动指定浏览器 exe 路径。

**Q：抓列表页被 Cloudflare 拦住**
程序已内置重试（等待预算 45s → 60s → 75s）。频繁出现时：确认代理可用、把「分片并发」调低、或把运行周期调长。

**Q：下载速度慢**
单部约 1~2GB、2000+ 分片，瓶颈通常是代理带宽。可调高「分片并发」到 48~96。

**Q：产物是 .ts 不是 .mp4**
没找到 ffmpeg。确认 `ffmpeg.exe` 与 exe 在同一目录（或放在 `bin\ffmpeg.exe`）。

**Q：中途关掉会怎样**
已解密的分片留在 `work/<番号>/`，下次同一部会续传，不重新下载。

**Q：为什么不直接全站抓**
`/hot/` 有 1595 页约 3.8 万部，按单部 2GB 算约 76TB。所以用「检测页数」控制每轮的抓取范围：默认 1 页（24 部），配合定时累积；想多抓就把页数调大，但建议同时设「每次最多下载」限制单轮总量，否则一轮可能触发几百 GB 下载。

---

## 从源码运行 / 重新打包

### 环境要求

- Windows 10/11
- Python 3.10+（开发环境用的是 3.15，代码未使用 3.11 之后的新语法，3.10 应可运行）
- 系统装有 Edge 或 Chrome（仅开发调试时需要；打包版用自带内核）

### 依赖与运行

```bash
git clone <repo-url>
cd JableTrayDownloader
pip install pystray pillow pycryptodome urllib3

python main.py --selftest     # 自检：探测浏览器 + 抓一页 + 解析（不下载）
python main.py --once         # 无界面跑一轮完整任务
python main.py                # 带界面运行
```

### 打包

```bash
python build.py               # 只打 exe → dist/JableTrayDownloader.exe
python build_release.py       # 打 exe 并组装完整发布目录 → release/JableTrayDownloader/
```

打包所需的外部资源（体积大，不入库，需自行获取）：

| 资源 | 获取方式 | 放置位置 |
|---|---|---|
| `ffmpeg.exe` | [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) 或 [BtbN](https://github.com/BtbN/FFmpeg-Builds/releases) 的 Windows 静态构建 | 项目根目录 |
| `browser\chrome-win64\` | `python -m playwright install chromium`，然后把 `%LOCALAPPDATA%\ms-playwright\chromium-<版本>\chrome-win64` 整个目录复制过来 | 项目根目录 `browser\` |

两样都可以缺省：没有 ffmpeg 输出 `.ts`，没有内置内核则回退用系统 Edge/Chrome。

### 调试辅助

- `fixtures/` 里存了站点页面快照，可在断网状态下回归测试 `app/parser.py` 的解析逻辑：

```bash
python -c "from app import parser; from pathlib import Path; \
print(len(parser.parse_list(Path('fixtures/list-hot-20260723.html').read_text(encoding='utf-8'))))"
```

- 静态检查：`python -m pyflakes app/*.py main.py build.py build_release.py`

---

## 免责声明

本项目仅用于个人学习与技术研究（浏览器自动化、HLS 协议、并发下载）。使用者需自行确保对下载内容的访问与使用符合当地法律及站点服务条款。作者不对任何使用后果负责。

---

## License

[MIT](LICENSE)

