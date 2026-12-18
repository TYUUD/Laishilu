# 来时路（Laishilu）交接文档

> 更新：2026-12-18 21:40 · 版本 v0.2.0（当前；v0.1.0 已冻结存档）· 工作区 `%USERPROFILE%\WorkBuddy\2026-12-17-22-05-32`（D 盘源码副本 `D:\Laishilu\src`）
> 面向：接手维护/继续开发的人（或下一次 AI 会话）。先读这一份，再按需看 `README.md`（用户向说明）与 `CHANGELOG.md`（变更记录）。
> 阅读提示：§1–§11 为项目整体框架（已按 2026-12-18 21:40 现状刷新）；§12 起是按时间追加的各轮改动记录；发版流程与版本号规则见 §21，v0.1.0 存档见 §22，v0.2.0 改动见 §23。

---

## 1. 一句话现状

「来时路」v0.2.0 已完成并打包部署到本机（v0.1.0 为冻结存档）：Windows 10/11 本机电脑使用习惯记录 + 年度总结，**Python 3.11+ 纯标准库（ctypes 调 Win32/GDI/GDI+）**，SQLite 单文件，托盘常驻 + 软件内主界面（含设置页）+ 单文件静态 HTML 年度报告。

| 项目 | 状态 |
|---|---|
| 验收 `python tests/acceptance.py` | **16/16 PASS**（2026-12-18 01:22:56，结果见 `acceptance_report.md`；此后仅有文档/脱敏改动，未重跑） |
| 打包产物 | `dist/来时路.exe` 15,739,831 字节（15.0MB，SHA256 `2f0030a3…`）；`release/Laishilu-v0.1.0-win64.zip` 15,568,720 字节（14.8MB，SHA256 `1ded78ec…`）+ `SHA256SUMS.txt` |
| 部署 | `D:\Laishilu\来时路.exe`（与 dist 哈希一致）+ 数据 `D:\Laishilu\data\`（便携模式：exe 同级有 `data` 目录）；托盘常驻运行中（onefile 引导进程 + 主进程共 2 个） |
| 桌面快捷方式 / 自启 | `%USERPROFILE%\OneDrive\Desktop\来时路.lnk` → `D:\Laishilu\来时路.exe`；`HKCU\...\Run\Laishilu` = `"D:\Laishilu\来时路.exe" --background` |
| 源码与 GitHub | **已开源**：https://github.com/TYUUD/Laishilu （Public，MIT，中英双语 README）；`main` 已推送；`v0.1.0` 标签冻结在存档基线提交；Release `v0.1.0` 含 `Laishilu-v0.1.0-win64.zip` + `SHA256SUMS.txt`；D 盘源码副本 `D:\Laishilu\src` 与远端同步 |
| 版本存档 | `D:\Laishilu\archives\v0.1.0\`（发布包、源码快照、本交接文档、校验和，见 §22） |
| 脱敏 | 公开仓库文件与全部历史提交已不含本机用户名/路径，提交身份为 `TYUUD <TYUUD@users.noreply.github.com>`，`LICENSE` 版权人 `TYUUD`（见 §20） |
| 待决策 | ① 字体：继续用子集（7.8MB）还是换完整字库（exe 再增约 17MB） ② exe 图标是否按 `assets/ICON_SPEC.md` 重做 ③ 可选：代码签名（避免 SmartScreen 提示） |

---

## 2. 交付物位置

工作区（源码主目录）：`%USERPROFILE%\WorkBuddy\2026-12-17-22-05-32\`
```
├─ README.md / README.en.md / CHANGELOG.md / LICENSE / acceptance_report.md / HANDOVER.md（本文）
├─ run.py                      源码入口（pythonw run.py）
├─ build.py                    PyInstaller 单文件打包 → release zip + SHA256（版本号读 laishilu/__init__.py）
├─ push_to_github.bat          一键推送脚本（首次建仓用；日常直接 git push origin main）
├─ assets/                     图标 + 界面截图（dashboard.png / settings.png / prompt.png、ICON_SPEC.md；*.miora 为预览缓存）
├─ demo/年度总结_2026_演示.html  演示数据生成的年度报告样例
├─ dist/来时路.exe              打包产物（git 忽略）
├─ release/Laishilu-v<版本>-win64.zip + SHA256SUMS.txt（git 忽略；当前 v0.2.0）
├─ scripts/make_icon.py        生成图标（Pillow，仅维护时用）
├─ scripts/make_fonts.py       生成内置思源黑体子集（fontTools，仅维护字体时用）
├─ scripts/make_shortcut.py    用 Shell COM 生成 Windows 快捷方式（ctypes，无第三方依赖）
├─ laishilu/                   全部运行时代码（见 §4）
├─ tests/acceptance.py         FR-01 ~ FR-16 验收脚本（约 1400 行）
└─ .workbuddy/memory/2026-12-17.md   开发工作日志（按时间记录每轮改动与踩坑，已 gitignore）
```

D 盘部署与存档：`D:\Laishilu\`
```
├─ 来时路.exe                正在运行的程序（与 release 包内 exe 一致）
├─ data\                     运行数据（usage.db + WAL、config.json、backups/、archive/、reports/、logs/）
├─ src\                      源码副本（已配 origin=https://github.com/TYUUD/Laishilu.git，可作为下一个工作区）
└─ archives\                各版本存档（只读）：v0.1.0\、v0.2.0\ 各含发布 zip、源码快照、HANDOVER 副本、SHA256SUMS.txt、ARCHIVE.txt
```

---

## 3. 本机运行状态（交接时）

| 项 | 值 |
|---|---|
| 数据目录 | `D:\Laishilu\data\`（便携模式：exe 同级有 `data\`；`usage.db` + WAL、`config.json`、`backups/`、`archive/`、`reports/`、`logs/`） |
| 程序位置 | `D:\Laishilu\来时路.exe`（单文件，无安装器，无需管理员） |
| 开机自启 | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 值名 `Laishilu`，命令 `"D:\Laishilu\来时路.exe" --background`（首次启动弹窗询问、默认「否」，用户选了「是」） |
| 托盘 | 图标在 Windows 11 右下角 `^` 隐藏区（已删除 `IsPromoted`，恢复系统默认折叠） |
| 运行进程 | 2 个 `来时路.exe`（PyInstaller onefile 引导进程 + 主进程），单实例互斥体 `Local\Laishilu_Instance` |
| 配置 `config.json` | 5s 轮询 / 30s 落库 / 300s 空闲阈值 / 14 份备份；`archive_dir` 未写 = `<数据目录>\archive`；`ui_font_size = medium`；`catalog_url`、`lookup_url` 为空（只下载不上传，实际也不联网） |
| 桌面快捷方式 | `%USERPROFILE%\OneDrive\Desktop\来时路.lnk` → `D:\Laishilu\来时路.exe`（工作目录 `D:\Laishilu`） |
| 旧位置 | C 盘 `%LOCALAPPDATA%\Laishilu`、`%LOCALAPPDATA%\Programs\Laishilu` 已清理；旧数据备份 zip 已核对并删除 |

> 注意：exe 移动位置后，需要在设置里重新保存一次开机自启（或重新运行 `--install-autostart`）；若新位置同级有 `data` 目录则自动使用便携数据目录。

---

## 4. 目录结构与模块职责

| 文件 | 职责 / 要点 |
|---|---|
| `laishilu/__init__.py` | `__version__ = "0.2.0"`、`__app_name__ = "来时路"`（发版改这里） |
| `laishilu/config.py` | `DEFAULT_CONFIG`、数据目录解析（`--data-dir` / `LAISHILU_DATA_DIR` / 默认 `%LOCALAPPDATA%\Laishilu`）、`Config.archive_dir` 可自定义；`__init__` **先读 config 再 ensure_dirs** |
| `laishilu/schema.sql` / `db.py` | 表：`usage_events`、`game_runs`、`catalog_entries`、`sync_log`、`meta`、`app_paths`（进程名 → exe 路径，取图标用）；WAL + `synchronous=NORMAL`；`db.connect(check_same_thread=False)` |
| `laishilu/win32.py` | ctypes：前台窗口、`GetLastInputInfo` 空闲、锁屏（`OpenInputDesktop`）、进程列表、exe 版本信息、单实例互斥体 |
| `laishilu/timesync.py` | NTP → HTTPS `Date` 头 → 本机时钟回退；只校准本工具时间基准，**不改系统时间**；写 `sync_log` |
| `laishilu/catalog.py` | 识别库：内置名单 + `games.json` + Steam/Epic/WeGame 本地清单 + exe 版本信息 + 安装路径判断平台；30 天在线同步（下载目录 / 可选上传去重未知进程名，仅进程名）并回填历史 |
| `laishilu/collector.py` | 前台会话状态机 + 空闲/锁屏/睡眠 + 后台游戏进程扫描（`game_runs`）；**自身进程 `fg.pid == os.getpid()` 以固定身份「来时路」记录**（只供左下角自身时长，统计里用 `report.NOT_SELF_SQL` 排除）；会话 key 不含窗口标题；前台进程路径变化时写入 `app_paths`（内存去重，只写一次） |
| `laishilu/storage.py` | 写入与刷新、每日 gzip 备份 + 轮转、跨年只读归档 `archive/usage_YYYY.db`、`next_reset_archive()` / `archive_and_reset()`（重置归档 + 清空 + 保留设置类 meta）、`Storage.read(fn)` 锁内只读查询 |
| `laishilu/scheduler.py` | 每日备份、跨年归档、12/31 00:00 预览版、次年 1/1 00:05 完整版、错过时点补生成、**绝不覆盖** |
| `laishilu/report.py` | SQL 聚合 + 单文件 HTML（内嵌 CSS/SVG、无脚本无外链）；`SELF_MATCH_SQL` / `NOT_SELF_SQL` 排除自身；`self_usage(conn,start,end)` 返回自身时长；重复生成另存 `_重生成_时间戳` |
| `laishilu/tray.py` | 托盘图标与菜单（打开主界面 / 暂停恢复 / 打开年度报告 / 打开数据目录 / 设置… / 退出）；`activate_existing()` 二次启动唤起已有主界面 |
| `laishilu/dashboard_ui.py` | **核心 UI**（约 1600 行）：主界面 + 设置页同一窗口（`view=dashboard|settings`），GDI+ 矢量绘制 + GDI ClearType 文本，DPI 感知，自适应布局；排行榜 / 最近记录行首软件图标（`_rank_icon` / `_icon_bitmap` / `_draw_icon`，缓存 GDI+ 位图并在 `_cleanup` 释放）；类名 `LaishiluDashboardWnd` |
| `laishilu/icons.py` | 软件图标与路径解析（纯 ctypes）：`resolve_exe()` 按 运行中进程 → 注册表 App Paths（**只读**枚举 HKLM/HKCU，FR-12 允许的唯一 HKLM 读点）→ 开始菜单 / 桌面 `.lnk`（Shell COM `IShellLinkW` 只读）；`load_bitmap()` 用 `PrivateExtractIconsW` 取 48×48 HICON（失败退回 `SHGetFileInfoW`）→ `GdipCreateBitmapFromHICON`；`dispose_bitmap()` / `clear_caches()` |
| `laishilu/gdiplus.py` | GDI+ 平面 API 最小封装：`fill_round_rect`、`fill_round_rect_grad`（`GdipCreateLineBrush` 线性渐变）、`fill_ellipse`、`stroke_polyline`、`bitmap_from_hicon` / `dispose_image` / `draw_bitmap_round`（位图圆角裁剪 + 高质量插值 + 可选描边）；每个图元 `CreateFromHDC → Flush → DeleteGraphics`；非 Windows 有同名占位函数 |
| `laishilu/fonts.py` | `ensure_fonts()`：`AddFontResourceExW(..., FR_PRIVATE=0x10)` 私有加载 `laishilu/fonts/LaishiluSans-{Regular,Medium,Bold}.otf`，返回 `"Laishilu Sans"`，失败回退 `"Microsoft YaHei UI"` |
| `laishilu/fonts/` | 内置字体（Regular/Medium/Bold，共 7.8MB）+ `OFL.txt` + `README.txt`（来源、子集范围、重新生成方法） |
| `laishilu/settings_ui.py` | 仅保留首次自启询问弹窗与原生对话框封装：`prompt_autostart` / `maybe_prompt_autostart` / `_msg_yes_no`（默认否）/ `_msg_info` / `_choose_folder`；`HINT_ON` / `HINT_OFF` |
| `laishilu/app.py` | 服务组装、命令行入口（`--background` / `--tick-once` / `--no-tray` / `--data-dir` / `--install-autostart` 等）、`enable_dpi_awareness()`、`open_dashboard(view=)`、`open_settings()`（切到主界面设置页）、`reset_data()`（先暂停采集） |
| `laishilu/install.py` | 开机自启读写 `HKCU\...\Run`；`Autostart`、`build_command()`（打包版指向 exe 并带 `--background`；源码运行指向 `pythonw run.py`） |
| `laishilu/seed.py` | 示例假数据 + 整年演示数据生成器（`demo/` 报告用） |

数据流：`collector` 每 5s 采前台 → 内存累积 → 每 30s `storage` 落库；`dashboard_ui` / `report` 只读查询 `usage.db`；`scheduler` 每日/跨年触发 `storage` 备份归档与 `report` 生成。

---

## 5. 必须守住的规则（红线 / 不变量）

1. **不统计自己**：主界面/设置页在前台时，自身会话以固定身份「来时路」（`process_name` 为实际进程名，`category=other`）记录，**只**用于左下角「来时路自身」时长胶囊；自身记录不进任何统计、排行榜、最近记录与年度报告（靠 `report.NOT_SELF_SQL` / `SELF_MATCH_SQL` 统一排除，新增查询必须带上）。
2. **自启绝不自动开启**：首次启动弹窗询问（`MB_DEFBUTTON2`，默认「否」），选「是」才写 HKCU Run；只问一次（meta `autostart_prompted=1`）；之后只在设置页开关。自启命令带 `--background`，不弹主界面。
3. **不弹保存对话框、不覆盖已有报告/归档**：目标存在则跳过或另存带时间戳文件名；归档文件设只读。
4. **无管理员权限**：只写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`。
5. **不上传使用记录**：仅当 `lookup_url` 非空时 POST 去重后的未知进程名（请求体只有进程名）；窗口标题、时长、路径不上传。默认只下载不上传。
6. **不改 Windows 系统时间**：校时只影响本工具时间基准。
7. **运行时零第三方依赖**：只用 Python 标准库 + ctypes 调系统 DLL（`user32/gdi32/gdiplus/kernel32/shell32/advapi32/...`）；打包期才用 PyInstaller / Pillow，维护字体才用 fontTools。
8. **年度报告不覆盖**：12/31 00:00 预览版（截至 12/30）与 1/1 00:05 完整版文件名不同；错过时点下次启动补生成。
9. **FR-12 静态扫描**：`tests/acceptance.py` 会对源码做红线静态检查（仅标准库、无保存弹窗、无管理员、无改系统时间等），新增代码别引入被禁 API/依赖。

---

## 6. UI 实现要点（最近一轮改动，最容易踩坑）

- **渲染**：已**放弃** 2x 超采样位图 + `StretchBlt`/`HALFTONE` 缩回（效果糊、锯齿），改为 1x 物理像素直接绘制：圆角卡片、徽标、圆点、进度条、勾选标记走 `gdiplus.py` 矢量路径（抗锯齿 + HighQuality PixelOffset）；文本走 GDI `CreateFontW` + `CLEARTYPE_QUALITY`。验收 FR-15 静态断言源码**不含** `HALFTONE`/`StretchBlt`，**必须含** `gdiplus`/`CLEARTYPE_QUALITY`/`ensure_fonts`。
- **字体**：`Laishilu Sans` 由用户提供的 `SourceHanSansSC-Regular-2.otf`（Regular）与系统 `C:\Windows\Fonts\NotoSansSC-VF.ttf` 经 fontTools `instantiateVariableFont`（wght 500/700）生成，统一改名后子集化（GB2312 6763 字 + ASCII + 拉丁 + 标点符号，约 8000 字，7.8MB），OFL 1.1。私有加载不装系统；生僻字由 Windows 自动回退。`build.py` 通过 `--add-data laishilu/fonts;laishilu/fonts` 打进 exe（exe 因此从 9.8MB 增至 15.0MB）。
- **布局**：逻辑坐标（96dpi DIP）→ 物理像素乘 `_k = dpi_scale`；**字体另乘字号档位系数 `_fs`**（`FONT_SIZE_SCALE = {small: 1.12, medium: 1.24, large: 1.36}`，默认 `medium`，存 `config.json` 的 `ui_font_size`；`_font()` 里 `dev = round(px * _fs * _k)`，`_tw()` 随之自适应）；`compute_layout(w,h)`：内容区限宽 1440 居中；顶部区域 `HEADER_H=54`、底部 `FOOTER_H=52`，KPI（`KPI_H=92`）与卡片区（限高 `MAX_GRID_H=640`）作为一块在 `HEADER_H` 与 `h-FOOTER_H` 之间垂直居中（`CONTENT_PAD_TOP=12`、`CONTENT_PAD_BOTTOM=10`）；`content_w >= 980` 宽屏两行（上 apps|games，下 categories|hourly|recent），窄屏三行（recent 通栏）；最小 860×700，默认 1120×760；`WS_OVERLAPPEDWINDOW` 可拖拽/最大化。
- **视觉主题（2026-12-18 最终版：浅灰底 + 白色卡片）**：背景 `_backdrop()` = 浅灰纯色 `C_BG/#F5F6F8`（**不使用渐变背景 / 柔光 / 玻璃 / 大白色面板**）；卡片 `_card()` = 白底 + 细边框 `C_BORDER` + 1px 轻投影（radius 14）；顶部在浅灰底上：深色品牌 `C_TEXT`、灰色副标题、状态胶囊（运行中绿底绿字 / 暂停琥珀底棕字）、浅灰分段控件（选中白底 + 细边框 + 深色加粗）；KPI 数值颜色按项区分（活跃时长 `C_ACCENT` 蓝、空闲未计入 `C_SUB`）；排行榜行首 `_rank_icon()` 优先画软件真实图标（24px 圆角 + `C_BORDER` 细描边），无图标时 `_monogram_badge()` 回退名称首字徽标（第 1 名琥珀橙渐变、2/3 名蓝渐变、其余淡蓝）；进度条 / 柱状图 `_grad()` 线性渐变（第 1 名与当前小时橙色）；底部自身胶囊与按钮为白底细边框药丸（hover 蓝底蓝字）；设置页同样浅灰底 + 白色卡片 `_setting_card()`（直接复用 `_card`）+ 白色药丸按钮，勾选框选中为纯 `C_ACCENT`；`gdiplus.py` 保留 `fill_round_rect_grad`（`GdipCreateLineBrush`），已删除 `fill_radial_glow` 与路径渐变绑定。
- **主界面**：顶部品牌 + 状态胶囊 + 今日/本周/本月/今年；4 KPI（活跃时长/使用过的软件/游戏时长/空闲未计入）；软件使用排行 Top6（不含游戏，行高 30，行首 24px 图标）；**独立游戏排行榜** Top6（前台时长 + 平台标签，行首 24px 图标）；分类占比（行高 24）；最近记录 6 条（行高 28，行首 18px 图标，进行中标注）；0–23 时柱状图；左下角自身时长胶囊；底部「数据目录 / 设置」（年度报告只在托盘右键菜单）；5s 自动刷新（`_paint_sig()` 含 `_font_size`，签名不变则不重绘，设置页不参与定时刷新）。
- **防闪烁**：`_on_paint` 先画到缓存的离屏位图（`_backbuffer()`：`CreateCompatibleDC` + `CreateCompatibleBitmap`，按客户区物理尺寸缓存），整帧完成后一次 `BitBlt` 上屏；`_cleanup` 先 `_free_backbuffer()` 再 `_clear_fonts()`；`WM_DPICHANGED` 按系统建议矩形 `MoveWindow`。`_paint_count` 供验收断言「数据未变不重绘」。
- **设置页**（同窗口，`view=settings`，右上角「← 返回主页面」action `back`）：开机自启开关 + 动态提示；数据位置 + 打开文件夹；存档位置 + 打开/更改（`SHBrowseForFolderW`）；重置数据（确认框写明新存档完整路径 → 归档为只读 `usage_reset_<YYYYMMDD-HHMMSS>.db`，重名加 `_2`，清空当前库保留设置类 meta）；**字体大小**（小/中/大分段，action `font:<key>`，`_set_font_size()` 清字体缓存 + 存 `config.json` + 重绘，`settings_texts["font_size"]` 供测试）。设置页内容总高 `SETTINGS_CONTENT_H = 630` 逻辑像素，卡片块在顶部区域与底边之间垂直居中，最小客户区 860×700 可完整显示。
- 自绘按钮命中区在 `win._hit_buttons`（action：`settings / back / autostart / open_data / open_archive / change_archive / reset / dir / font:<small|medium|large> / range:<today|week|month|year>`），tab 区在 `win._tab_rects`，测试用 `click_dashboard_action()` 在窗口线程内点击；`settings_texts` 暴露设置页当前文本供断言。
- **GDI+ 与 GDI 混用**：每个图元单独 `CreateFromHDC → ... → DeleteGraphics`，不要长期持有 `Graphics` 跨 GDI 文本调用。

---

## 7. 构建、部署与发布

```bat
:: 0) 改版本号（唯一来源：laishilu/__init__.py 的 __version__；同步补 CHANGELOG / README）
:: 1) 验收 → 打包（需 pyinstaller、pillow；仅打包期依赖）
python tests/acceptance.py      :: 约 30~60 秒；输出 acceptance_report.md（会真实建/关托盘与主界面窗口，不改系统设置）
python build.py                 :: → dist\来时路.exe + release\Laishilu-v<版本>-win64.zip + SHA256SUMS.txt
python build.py --no-zip        :: 只要 exe

:: 2) 部署到本机（先退出正在运行的实例，再覆盖；托盘隐藏窗口不响应 taskkill，用 PowerShell 强停）
powershell -Command "Get-Process -Name '来时路' -ErrorAction SilentlyContinue | Stop-Process -Force"
copy /Y dist\来时路.exe D:\Laishilu\来时路.exe
:: 双击桌面快捷方式或 D:\Laishilu\来时路.exe 启动（数据固定在 D:\Laishilu\data，无需迁移）
```

- 打包参数：`--onefile --windowed --name 来时路 --icon assets/laishilu.ico --version-file build/version_info.txt`，`--add-data` 打进 `schema.sql` 与 `fonts/`；`build.py` 自动读 `laishilu/__init__.py` 的 `__version__`（写入 exe 版本资源与发布包名）。
- 图标由 `scripts/make_icon.py` 生成（当前 `assets/laishilu.ico` 是脚本生成的占位图标，build 不会重生成；若按 `assets/ICON_SPEC.md` 重做，替换该文件后重打包即可）。
- 重生成字体：`scripts/make_fonts.py`（需 `fonttools`；来源、子集范围见 `laishilu/fonts/README.txt`）。
- 生成快捷方式：`scripts/make_shortcut.py <目标exe> <lnk路径> [工作目录] [描述]`（ctypes 调 Shell COM，无需第三方库）。
- 版本号改动点：`laishilu/__init__.py`（**唯一来源**，改这里即生效于 exe 版本资源与发布包文件名）、`CHANGELOG.md`（新增版本条目）、`README.md` / `README.en.md`（徽章与下载文件名若写死版本）；`acceptance_report.md` 重跑自动生成。

### Git 与 GitHub

- 仓库：`origin` = `https://github.com/TYUUD/Laishilu.git`（Public，MIT）；`main` 已推送，长期只维护 `main` 一条分支。
- 提交身份：仓库级与全局 git config 均为 `TYUUD <TYUUD@users.noreply.github.com>`；全部公开历史已脱敏（§20）。
- 标签：`v0.1.0` 冻结在 **v0.1.0 存档基线提交**（annotated tag，`git ls-remote --tags origin` 可查）；**已发布的版本标签不再移动**，后续发版打新标签（见 §21）。
- 发布：`git push origin main` → `git push origin vX.Y.Z` → 在 GitHub Releases 为该标签创建 Release（中英双语说明），上传 `release/Laishilu-<标签>-win64.zip` 与 `SHA256SUMS.txt`。上传附件文件名保持纯英文（GitHub 会吞中文文件名）。
- 认证：GitHub 凭据保存在 Windows 凭据管理器（GCM，`git credential fill` 可取，40 位 token），不在仓库与文档里；API 操作时临时读取、用完即弃，不写文件。
- `.gitignore` 忽略：`build/`、`dist/`、`release/`、`*.spec`、`*.db*`、`*.log`、`*.miora`、`.workbuddy/`、`__pycache__/`。
- 本机源码副本：`D:\Laishilu\src`（同一 `origin`）。在工作区提交推送后同步：在该目录 `git fetch origin --force --tags && git reset --hard origin/main`；若改在那边开发，回到工作区做一次 `git fetch origin && git reset --hard origin/main` 即可。

---

## 8. 已知限制 / 待决策 / 后续可做

**已知限制（已写入 README/CHANGELOG）**
- 仅 Windows 10/11；会话结束时间误差 ≤ 1 个轮询周期（默认 5s）。
- exe 未代码签名，首次运行可能有 SmartScreen 提示。
- 无现成公共「进程名→软件名」接口，`lookup_url` 默认空（只下载不上传，实际联网同步默认不生效）；识别主要靠本地能力（版本信息、Steam/Epic 清单、内置名单、`games.json`）。
- 开机自启命令写的是 exe 绝对路径，移动 exe 后需重设自启。

**待用户决策（截至 2026-12-18 02:40）**
1. **字体子集 vs 完整字库**：当前为子集（7.8MB，exe 15.0MB）；换完整思源黑体三字重预计 exe 再增约 17MB（~32MB），换取生僻字也由内置字体渲染（目前靠系统回退，不影响显示）。
2. ~~GitHub 推送与标签~~：**已完成**——仓库公开（`TYUUD/Laishilu`，MIT），`v0.1.0` 已冻结为存档基线并发布 Release。
3. **exe 图标**：暂用脚本生成的占位图标；用户若让 mimax 画好新图标，按 `assets/ICON_SPEC.md` 的尺寸替换 `assets/laishilu.ico` 后重新打包即可（属于新版本改动，升版本号发版）。
4. **代码签名 / 跨设备同步**：均为可选，目前未做（当前明确只存本机、不上传使用记录）。

**可选的后续改进（未做，按需）**
- 代码签名（避免 SmartScreen）；托盘双击/单击行为微调；设置页增加「立即备份 / 立即生成报告」；报告历史列表；跨设备同步（会触碰「不上传使用记录」红线，需重新评估隐私设计）。

---

## 9. 环境与踩坑备忘（Windows 本机）

- **Git Bash 反斜杠被转成正斜杠**：命令行参数里的 `\` 会变 `/`；`catalog.py` 已统一 `.replace("/", chr(92))`；写含反斜杠的测试请落文件执行。
- **安全策略限制**：`reg.exe` 在程序黑名单（不能查注册表，用 Python `winreg` 读）；PowerShell `Add-Type` 被拦截；PowerShell COM（`WScript.Shell`）被拦截；无 `pywin32`。
- **快捷方式**：用临时安装的 `pylnk3` 生成标准 `.lnk`（手写二进制缺目标 ID 列表会报"没有关联"）；临时工具目录 `build/_lnktool` 已删。桌面路径被 OneDrive 重定向到 `%USERPROFILE%\OneDrive\Desktop`。
- **截图**：用临时脚本 `PrintWindow(PW_RENDERFULLCONTENT) + GetDIBits + PIL` 后台抓取，不抢焦点；脚本 `build/capture_win.py` 已删，需要时重建。`assets/*.miora` 是预览缓存，可忽略。
- **Win32 细节**：`GetStockObject` 在 `gdi32`（不是 user32）；`GetTextFaceW` / `SetTextColor` 在 `gdi32`；`COLOR_BTNFACE = 15`；`FindWindowW` 找不到返回 `0` 而非 `None`；`GetTextExtentPoint32W` 在 `gdi32`。
- **PyInstaller onefile**：运行时同时有引导进程 + 主进程两个同名 exe；数据不写安装目录，写 `%LOCALAPPDATA%\Laishilu`；`--add-data` 的源路径用 `;` 分隔。
- **测试变量遮蔽**：曾出现 `tx, ty, tw, th, _ = win._tab_rects[3]` 覆盖线程变量 `th`，已改名 `tab_x...`。
- **进程管理**：外部进程用 PowerShell 工具；不要在 Python 里 `subprocess` 调 `powershell`；Bash 里不要用 `&` 后台挂进程。**关闭正在运行的实例**：`taskkill /IM 来时路.exe` 不能可靠让托盘隐藏窗口退出（实测进程仍在），需要 PowerShell `Stop-Process -Name 来时路 -Force`；强制结束会丢失最近 ≤30 秒未落库的会话（下一 tick 会重建会话，影响很小）。
- **开发日志**：`.workbuddy/memory/2026-12-17.md` 按轮次记录了每项需求的实现细节与踩坑，继续开发时先追加记录。

---

## 10. 常见维护任务速查

| 想做什么 | 改哪里 / 怎么做 |
|---|---|
| 改主界面布局/配色/卡片 | `dashboard_ui.py` 的 `compute_layout()` 与绘制函数；改完跑 `python tests/acceptance.py`（FR-15 会检查静态断言与真实窗口） |
| 加一个统计指标 | `report.build_report_data()` 加聚合 → `dashboard_ui` / `report` HTML 使用；注意 `NOT_SELF_SQL` |
| 改自启行为 | `install.py`（`build_command` / `Autostart`）、`settings_ui.py`（询问弹窗）、`dashboard_ui.py` 设置页 `_toggle_autostart` |
| 改归档/重置逻辑 | `storage.py`（`archive_and_reset` / `next_reset_archive`）、`app.reset_data()` |
| 改识别规则/游戏名单 | `catalog.py`、`config.json` 的 `exclude_processes` / `allowed_system_tools`、`games.json` |
| 改报告模板 | `report.py` 内嵌 CSS/SVG 字符串；重新生成样例：`python -m laishilu.seed` 相关函数（见 `seed.py`） |
| 重打 release | 改版本号 → `python build.py` → 跑验收 → 复制 exe 部署 → 移动/新建 tag |
| 恢复数据 | 解压 `%LOCALAPPDATA%\Laishilu\backups\usage-YYYY-MM-DD.db.gz` 覆盖 `usage.db`（先退出程序） |

---

## 11. 交接检查清单

- [x] 源码、构建脚本、验收脚本、README/CHANGELOG 齐全，工作区 git 干净
- [x] 16/16 验收通过，结果已写入 `acceptance_report.md`
- [x] exe 已打包、部署、桌面快捷方式可用、自启已按用户选择注册、托盘隐藏区正常
- [x] 数据目录/存档目录/重置归档/年度报告逻辑已测
- [x] 主界面防闪烁（离屏双缓冲 + 数据未变不重绘）、底部移除「打开年度报告」按钮（托盘保留）
- [x] 「来时路自身」角落胶囊有数据：自身会话以固定身份「来时路」记录，统计 / 排行榜 / 最近记录 / 报告全部排除（FR-03 已覆盖）
- [x] 界面字号整体放大两档并作为默认「中」；设置页可调「小 / 中 / 大」并保存 `ui_font_size`（FR-16 已覆盖）
- [x] 已开源到 GitHub（`TYUUD/Laishilu`，Public / MIT，中英双语 README + LICENSE），`main` 与 `v0.1.0` 标签已推送，Release `v0.1.0` 附件已上传验证可下载
- [x] 公开仓库脱敏（§20）：版权人 / 文档路径 / 提交身份统一为 `TYUUD` 与 `%USERPROFILE%`，全部历史提交已重写并 force push
- [x] `v0.1.0` 版本存档（§22）：`v0.1.0` 标签冻结于存档基线，本机 `D:\Laishilu\archives\v0.1.0\` 留档，后续按 §21 递增版本号
- [ ] （待用户）决定字体子集是否换完整字库（换则升版本号，如 v0.2.0）
- [ ] （待用户）exe 图标是否重做（换则升版本号）

---

## 12. 2026-12-18 修复与全项目审查记录

**用户反馈的两个问题**
1. 主界面「时不时刷新一下」：原因是 `WM_TIMER` 每 5 秒无条件 `_invalidate()`，且 `WM_PAINT` 直接用 `BeginPaint` 的窗口 DC 逐图元绘制（先铺背景再画卡片/文字，耗时几十毫秒），肉眼能看到重绘过程。修复：① 离屏双缓冲（`_backbuffer()` 按客户区物理尺寸缓存内存位图，整帧画完一次 `BitBlt`）；② `_paint_sig()` 签名不变就不重绘（暂停/无变化时 0 重绘）；③ 设置页不参与定时刷新；④ 顺带处理 `WM_DPICHANGED`。验收新增：`CreateCompatibleDC`/`BitBlt` 静态断言、`_bb_size` 等于客户区物理尺寸、数据未变时 `WM_TIMER` 不增加 `_paint_count`。
2. 底部「打开年度报告」按钮已移除（`_draw_footer` 只剩「数据目录 / 设置」；`_on_button` 去掉 `report` 分支；年度报告仍可从托盘右键打开）。`assets/dashboard.png` 已用新界面重抓。

**全项目审查后做的清理（行为不变，验收仍 16/16）**
- 删除死代码：`Collector.run_forever`（未被调用，后台循环在 `app._service_loop`）、`LaishiluApp.open_archive_dir`（设置页已自己打开存档目录）、`db.table_names`、`scheduler.py` 未使用的 `import time`、`_row_geom` 多余的 `dc` 参数。
- 删除未使用配置项 `include_window_titles_in_report`（报告从未展示标题，避免误导）。
- `scheduler._data_years` 改走 `storage.read()`（原来直接读 `storage.conn`，与采集线程并发时少一层锁保护）。
- `storage.daily_backup` 的 gzip 改为先写 `.tmp-<name>.gz` 再 `os.replace`，避免异常中断留下半截备份被误认为已完成。
- `tray.py`：`IS_WINDOWS` 写法统一为 `sys.platform`；去掉 `WM_LBUTTONDBLCLK` 分支（左键单击已打开主界面，双击会重复触发）。
- `win32.py` 注释错字（工作station → 工作站）；`catalog.resolve_game` 避免对同一路径重复调用 `platform_from_path`；`settings_ui._choose_folder` 注明 `initial` 仅为接口兼容。

**审查过、判断无需改动（避免过度优化）**
- `gdiplus.py` 每个图元单独 `CreateFromHDC → Flush → DeleteGraphics`：帧内图元约 100 个，实测绘制耗时足够低，换成共享 `Graphics` 会破坏现有安全边界与验收断言，不改。
- `dashboard` 复用 `build_report_data()` 会多算 `monthly/weekday/unknown` 三个仪表盘不用的聚合：每 5 秒多 3 条走索引的 SQL，可忽略，不改。
- `catalog.sync()` 在 `catalog_url`/`lookup_url` 都为空时仍每 30 天写一条 `sync_log`（source=none）：行为无害，保留以便本地 `games.json` 回填历史仍会执行。
- `collector.flush()` 对进行中会话按 `end-start` 写 `duration_sec`（不扣空闲）：空闲超过阈值会立刻收尾并记 `idle_sec`，与设计一致，不改。
- `README` 未加 `HANDOVER.md` 到目录结构：release zip 只带 README，避免 zip 内 README 引用不存在的文件。

---

## 13. 2026-12-18 修复「来时路自身」角落胶囊一直是 0 秒

**现象**：主界面左下角胶囊「来时路自身 · 0 秒」始终不变。
**根因**：`collector.py` 旧逻辑 `if not res.track or int(fg.pid or 0) == os.getpid(): self._close_session(now)` 直接丢弃自身窗口的会话，从不写入 `usage_events`，`report.self_usage()` 自然永远查不到数据（与「角落单独展示自身时长」的需求不一致）。
**修复**：
- `collector.tick()`：`fg.pid == os.getpid()` 时不再跳过，而是用固定身份 `Resolved(app_name=__app_name__("来时路"), category="other", track=True)` 正常走会话状态机（`process_name` 仍记实际进程名，如 `来时路.exe`）；仅 `not res.track` 才跳过。
- 所有统计 / 排行榜 / 最近记录 / 年度报告仍通过 `report.SELF_MATCH_SQL` / `NOT_SELF_SQL`（`process_name IN ('来时路.exe','Laishilu.exe','laishilu.exe') OR app_name LIKE '来时路%'`）排除自身；`unknown_processes` 靠 `lower(app_name)=lower(process_name)` 不会把自身当未知进程上传。
- 验收 FR-03 新增用例：`fg.pid == os.getpid()` 连续 20s → 库内一条 `("来时路", "来时路.exe", …, "other")`；`self_usage.active_sec == 20`、`kpis.active_sec == 0`、`top_apps` 与 `recent` 不含自身。
- 重打包部署（exe 15,734,968 字节，SHA256 `c18966cd…`），实测新实例打开主界面约 30s 后库内出现 `来时路 来时路.exe 25 other`，`self_usage.active_sec = 25`，`top_apps` 无自身。
- 注：自身时长与其它软件一样每 `flush_interval_sec`（30s）落库一次，界面 5s 刷新，所以胶囊数值约每 30 秒增长一次，属正常。

---

## 14. 2026-12-18 界面字号整体放大一档 + 设置页「字体大小」（小 / 中 / 大）

**需求**：界面字体整体太小，整体放大一档；设置里增加字体大小调整，并把放大后的这一档设为默认「中」。
**实现**：
- `dashboard_ui.py` 新增 `FONT_SIZE_TABS = [(small,小),(medium,中),(large,大)]`、`FONT_SIZE_SCALE = {small:1.0, medium:1.12, large:1.24}`、`DEFAULT_FONT_SIZE="medium"`、`font_scale(key)`。`DashboardWindow.__init__` 从 `config.get("ui_font_size")` 读取（缺失/非法回退 medium），`_fs = font_scale(...)`。
- `_font(px, weight)` 的设备字号改为 `round(px * _fs * _k)`；`_tw()` 走 `_font` 因此所有自适应宽度（footer 按钮、胶囊、设置页返回按钮等）随字号自动变化。
- 设置页新增第 5 张卡片「字体大小」：右侧分段控件「小 / 中 / 大」（每项 66×28，action `font:small|medium|large`，选中白底高亮、hover 白底）。`_on_button` 识别 `font:` 前缀 → `_set_font_size(key)`：更新 `_font_size/_fs`、`_clear_fonts()`、写 `config.json`（`ui_font_size`）、`_invalidate()`；`settings_texts["font_size"]` 暴露当前档位。`_paint_sig()` 加入 `_font_size`。
- 布局同步适配放大后的字号：`MIN_H` 640→700、`KPI_H` 86→92、`STATUS_W` 100→108；KPI 三段文本框高度/位置调整；排行榜行高 28→30（徽标/标签/进度条/文字同步）、分类行高 22→24、最近记录行高 26→28、小时刻度框高 14→16；设置页卡片间距 14→12 并收紧 h2 104 / h3 112 / h4 100，新增 h5 76，总高约 674 ≤ 700（最小窗口可完整显示，无滚动条）。
- 验收 FR-16 新增：默认 `_font_size == "medium"`、`_fs == FONT_SIZE_SCALE["medium"]`、三档递增（当前值见 §15）；真实窗口内依次点击 `font:large` / `font:small` / `font:medium`，断言 `_fs`、`settings_texts["font_size"]`、`config.json` 持久化（`Config(dir).get("ui_font_size")`）全部同步。FR-16 描述补「字体大小可调」。
- 截图核对：默认（中）1120×760、最小客户区 860×700（窄屏三行）以及「大」档均无文字裁剪/重叠；`assets/dashboard.png`、`assets/settings.png` 用中档新界面重抓。
- 打包部署：`python build.py` → exe 15,736,338 字节 SHA256 `744e96bd…`，zip 15,563,840 字节 `de37c46b…`；旧实例 `Stop-Process -Force` 后部署并重启。
- 注意：老用户的 `config.json` 没有 `ui_font_size` 键时按默认「中」处理，首次在设置页点击档位才会写入该键。

---

## 15. 2026-12-18 字号档位整体上调一档（原「中」→ 新「小」，默认「中」= 1.24）

**需求**：上一轮的默认「中」（1.12）仍然偏小，把原来的「中」改叫「小」，默认「中」再大一档。
**实现**：
- `dashboard_ui.py`：`FONT_SIZE_SCALE = {"small": 1.12, "medium": 1.24, "large": 1.36}`（步长仍为 0.12），`DEFAULT_FONT_SIZE = "medium"` 不变；原「中」1.12 现为「小」，原「大」1.24 现为默认「中」，新增「大」1.36。布局常量无需改动（1.24 此前已作为「大」验证过，1.36 实测无裁剪）。
- 验收 FR-16 断言改为 `small == 1.12`、`medium == 1.24`、`large == 1.36`，其余点击切换 / 持久化断言不变。16/16 PASS。
- 截图核对：默认「中」1.24 与「大」1.36 在 1120×760 与最小客户区 860×700 下主界面、设置页均无裁剪/重叠；最小宽度下 KPI 副标题、较长软件名按设计省略。`assets/dashboard.png`、`assets/settings.png` 已用新默认「中」重抓。
- 打包部署：exe 15,735,449 字节 SHA256 `69b4d9ca…`，zip 15,563,029 字节 `8bd1a394…`；旧实例强制结束后部署重启。
- 注意：老配置里已保存 `ui_font_size` 的用户按档位名沿用（原选「小」= 1.0 的用户现在会变成 1.12，原选「大」1.24 的变成 1.36），符合「整体上调一档」的预期。

---

## 16. 2026-12-18 界面视觉改版（现代蓝紫渐变 SaaS 风格）

**需求**：参考用户提供的现代 UI 截图（蓝紫渐变背景、大标题、白色圆角面板、柔和投影卡片、琥珀橙高亮、胶囊按钮），更新一版主界面与设置页视觉。
**实现**：
- `gdiplus.py`：新增 `fill_round_rect_grad()`（`GdipCreateLineBrush` 线性渐变填圆角路径）与 `fill_radial_glow()`（`GdipCreatePathGradientFromPath` 径向光晕：中心 RGBA → 边缘同色 alpha 0）；非 Windows 有占位，不可用时 `dashboard_ui._grad` 回退纯色。GDI+ 在 HDC 上对半透明 RGBA 颜色能正常 alpha 混合（已用真实截图确认）。
- `dashboard_ui.py` 配色与视觉：背景 `_backdrop()` 为蓝→紫斜向渐变 `C_BG_FROM/#306AF6`→`C_BG_TO/#8A6AF7` + 3 团柔光；顶部渐变区（`SHEET_TOP=54`）放白色品牌 / 白色半透明副标题 / 玻璃胶囊状态 / 玻璃胶囊时间段（选中白色药丸）；主体为 `_sheet()` 白色圆角大面板（24 圆角 + 多层低透明投影）包住 KPI 与所有卡片，卡片为 `_card()` 白底 + 细边框 + 轻投影；排行榜前三名 `_rank_badge()`：第 1 名琥珀橙渐变、2/3 名蓝紫渐变、其余淡蓝；进度条与柱状图用 `_grad()` 渐变（第 1 名与当前小时橙色）；「进行中」与「峰值」改为小胶囊；底部渐变区为玻璃胶囊自身时长 + 玻璃胶囊「数据目录 / 设置」按钮。
- 布局：`compute_layout` 改为围绕白面板计算（`sheet` 矩形、`SHEET_PAD_TOP=12`、`SHEET_PAD_BOTTOM=10`、`SHEET_PAD_X=14`、`FOOTER_H=52`、`KPI_H=92`、`MAX_GRID_H=640`），白面板在顶部渐变区与底部按钮之间垂直居中，宽屏/窄屏分支、最小 860×700、限宽 1440 保持不变；`_text_block` 行距随 `_fs` 放大。默认 1120×760 时 `KPI_Y=66`、网格高度 524，与原布局几乎一致，保证已有验收布局断言通过。
- 设置页 `_draw_settings` 重写：渐变背景 + 居中悬浮白面板（`SETTINGS_SHEET_H=630`，在可用高度内垂直居中）+ 5 张淡蓝灰卡片 `_setting_card`（`C_TINT`）+ 白色药丸按钮（`_button` 新增 `kind="glass"` / `radius` 参数）；顶部返回按钮改为玻璃胶囊；勾选框选中为蓝紫渐变 + 白色勾；字体分段控件选中白底蓝字。`_hit_buttons` 的 action 名、`settings_texts` 键、布局顺序全部保留，FR-16 行为断言不变。
- 验收：FR-15 新增静态断言 `fill_round_rect_grad` / `fill_radial_glow` / `_backdrop` / `_sheet` 与 `gdiplus.py` 的 `GdipCreateLineBrush` / `GdipCreatePathGradientFromPath`。16/16 PASS。
- 截图核对：默认「中」1.24 与「大」1.36 在 1120×760、860×700 下主界面与设置页均无裁剪/重叠；`assets/dashboard.png`、`assets/settings.png` 已更新为新版截图（中档）。
- 打包部署：exe 15,742,566 字节 SHA256 `fcbf66d8…`，zip 15,570,683 字节 `5b0a5dd7…`；旧实例强制结束后部署重启。
- 注意：`CAT_RGB` 图例色仍来自年度报告的 `CAT_COLORS`（语义色，未改）；排行榜行 `color_of` 参数现仅保留签名未使用（条色统一按名次渐变）。


---

## 17. 2026-12-18 视觉回归：去掉渐变背景，改为浅灰底 + 白色卡片（参考新截图）

**需求**：用户重新给了一张参考截图（浅灰底、白色圆角卡片、细边框、深色粗标题、蓝/橙点缀），明确不要蓝紫渐变背景（「不想要那个渐变色底部」），按新参考重做一版视觉。
**实现**：
- `dashboard_ui.py` 配色：删除 `C_BG_FROM/C_BG_TO/C_GLOW_1..3/C_GLASS*/C_WHITE*/C_SHEET/C_TINT/C_SHADOW`，新增 `C_BG=(245,246,248)`、`C_BORDER=(230,234,240)`、`C_GREEN_SOFT/C_GREEN_BORDER`、`C_AMBER_BORDER`、`C_SEG_BG=(234,237,243)`、`C_SEG_BORDER=(214,219,228)`；`C_ACCENT=(37,99,235)`、`C_ACCENT_DARK=(29,78,216)`、`C_ACCENT_SOFT=(238,243,255)`、`C_HOVER_ROW=(246,248,252)`、渐变端点 `C_GRAD_BLUE_*` / `C_GRAD_AMBER_*` 同步微调。
- `_backdrop()` 改为 `_fill(dc,0,0,w,h,0,C_BG)` 纯浅灰底；删除 `_glow()`、`_sheet()`（及 `_draw` / `_draw_settings` 里的调用）；`_card()` 简化为 1px 向下轻投影 `(15,23,42,10)` + 白底 + `C_BORDER`，radius 14；`_setting_card()` 直接调 `_card()`；`_button()` 去掉 `kind="glass"` 分支，普通按钮白底细边框、hover 蓝底蓝字（`C_ACCENT_SOFT` + 蓝字）。
- 顶部 `_draw_header`：深色 `C_TEXT` 品牌 + `C_FAINT` 副标题；状态胶囊运行中绿底绿字（`C_GREEN_SOFT`/`C_GREEN_BORDER`）、暂停琥珀底棕字（`C_AMBER_SOFT`/`C_AMBER_BORDER`）；时间段切换为浅灰分段控件 `C_SEG_BG`，选中项白底 + `C_SEG_BORDER` + 深色加粗，未选中 `C_SUB`。
- KPI 数值按项着色：活跃时长 `C_ACCENT`、软件/游戏 `C_TEXT`、空闲未计入 `C_SUB`。
- 底部 `_draw_footer`：自身胶囊白底细边框 + 蓝色圆点 + `C_SUB` 文字；「数据目录 / 设置」白底药丸按钮，hover 蓝底蓝字。
- 设置页 `_draw_settings`：浅灰底 + 白色卡片（无大面板、无浮层），返回按钮为普通白底药丸，勾选框选中为纯 `C_ACCENT`，字体分段控件选中白底深色字。
- 布局常量改名去「SHEET」：`HEADER_H=54`、`CONTENT_PAD_TOP=12`、`CONTENT_PAD_BOTTOM=10`、`SETTINGS_CONTENT_H=630.0`；`compute_layout` 去掉 `sheet` 矩形（保留 `block_top`/`kpi_top`），居中逻辑不变，几何尺寸与原版一致。
- `gdiplus.py` 删除 `fill_radial_glow()` 与 `GdipCreatePathGradientFromPath / GdipSetPathGradientCenterColor / GdipSetPathGradientSurroundColorsWithCount / GdipGetPointCount / GdipAddPathEllipse` 绑定及非 Windows 占位；保留 `fill_round_rect_grad()`（`GdipCreateLineBrush`）。
- 验收 FR-15 静态断言更新：含 `fill_round_rect_grad`/`_backdrop`/`C_BG = `，**不含** `fill_radial_glow`/`C_GLASS`/`C_BG_FROM`/`_sheet(`；`gdiplus.py` 含 `GdipCreateLineBrush`、不含 `GdipCreatePathGradientFromPath`。**16/16 PASS**。
- 截图核对：真实数据副本下默认 1120×760 与最小 860×700 的主界面、设置页均无裁剪/重叠；`assets/dashboard.png`、`assets/settings.png` 已更新。
- 打包部署：exe 15,738,556 字节 SHA256 `3ddee28b…`，zip 15,566,443 字节 `14e9e04d…`；旧实例强制结束后部署重启。

---

## 18. 2026-12-18 01:50 迁移到 D 盘（便携数据目录）+ 修复桌面快捷方式

**起因**：桌面快捷方式双击无反应。排查发现 `.lnk` 指向正确，但 `%LOCALAPPDATA%\Programs\Laishilu\来时路.exe` 在 01:26 被删（目录清空、不在回收站），数据目录完好。用户随后要求程序不要放 C 盘，改到 D 盘。

**实现**：
- `laishilu/config.py`：新增 `portable_data_dir()`；数据目录优先级改为 **显式参数 > `LAISHILU_DATA_DIR` 环境变量 > exe 同级 `data` 目录（仅 `sys.frozen` 打包运行时） > `%LOCALAPPDATA%\Laishilu`**。`default_data_dir()` 里先查便携目录。
- 重新打包：`dist/来时路.exe` 15,739,831 字节 SHA256 `2f0030a3…`，`release/来时路-v0.1.0-win64.zip` 15,567,759 字节；验收 16/16 PASS。
- 迁移部署：`D:\Laishilu\来时路.exe` + `D:\Laishilu\data\`（原 C 盘 `usage.db`/`usage.db-wal`/`config.json`/`backups`/`logs`/`reports`/`archive` 完整复制，旧数据另打包为 `D:\Laishilu\_backup_C_data_20261218.zip`）；C 盘旧 `Programs\Laishilu\`、`AppData\Local\Laishilu\` 已清理。
- 桌面快捷方式：新增 `scripts/make_shortcut.py`（ctypes 调 Shell COM `IShellLinkW` + `IPersistFile`，无需 pywin32/pylnk3；注意 Git Bash 传参会把反斜杠转成正斜杠，需在 Python 内用 `chr(92)` 拼路径），生成 `%USERPROFILE%\OneDrive\Desktop\来时路.lnk` → `D:\Laishilu\来时路.exe`（工作目录 `D:\Laishilu`）。
- 开机自启：`HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 的 `Laishilu` 值改为 `"D:\Laishilu\来时路.exe" --background`。
- 验证：经桌面快捷方式启动后进程路径为 `D:\Laishilu\来时路.exe`，主窗口「来时路 · 使用记录」出现，`D:\Laishilu\data\usage.db-wal` 持续更新，C 盘旧数据未被触碰（已删）。
- 附：本机 Python 3.13 环境里 PyInstaller 需 `pip install pyinstaller`（本次重装，版本 6.22.3）。

---

## 19. 2026-12-18 02:10 首次推送到 GitHub（中英文双语文档）

- 用户要求上传 GitHub 并「用中文和英文标注」，说明自己不会写代码、项目全部由 AI 完成。新增：`README.en.md`（完整英文说明，含 About 声明）、`README.md` 顶部「简体中文 | English」切换 + 中英双语「关于本项目」、`LICENSE`（MIT，Copyright 2026 TYUUD，字体仍为 SIL OFL 1.1）；README/英文 README 声明「作者不会写代码，全部由 AI（WorkBuddy）生成」。
- 仓库：`https://github.com/TYUUD/Laishilu`（用户 GitHub 用户名 `TYUUD`）。`origin` = `https://github.com/TYUUD/Laishilu.git`，`main` 已推送，标签 `v0.1.0` 重新打到最新提交（annotated tag，force push）。
- 认证：本机 Git Credential Manager 已有 GitHub 凭据（`git credential fill` 可取 40 位 token），推送与 API 均直接可用；首次 push 时 `git remote` 报仓库改名（大小写 `Laishilu`）。
- Release：`v0.1.0 · 来时路首个公开版本 / First public release`（id `486814994`），附件 `Laishilu-v0.1.0-win64.zip`（15,568,720 字节，SHA256 `1ded78ec…`）与 `SHA256SUMS.txt`；仓库 description 中英双语、topics 9 个（windows/python/sqlite/time-tracker/usage-tracker/productivity/annual-report/desktop-app/local-first）。
- 坑：GitHub 上传附件会丢掉中文文件名（`来时路-v0.1.0-win64.zip` 变成 `-v0.1.0-win64.zip`）→ `build.py` 发布包改名 `Laishilu-v<版本>-win64.zip`、内层目录 `Laishilu-v<版本>`，文档同步替换；发布包 zip 不再依赖中文名。
- 文档：README「推到 GitHub」改为已上线地址 + 发新版本步骤；推送后工作区改动都要同步到 `D:\Laishilu\src`（用户可能切到该目录当工作区）。

---

## 20. 2026-12-18 02:20 公开仓库脱敏（本机用户名 / 路径 / 提交身份）

**起因**：公开仓库自查时发现 `LICENSE` 版权署名、`HANDOVER.md` 里的本机路径（含系统用户名）、`scripts/make_fonts.py` 示例路径，以及全部历史提交的作者名/邮箱都用了本机用户名。同时再次确认**没有**任何密码、Token、数据库、`config.json`、日志或 `.workbuddy/` 被跟踪（`.gitignore` 覆盖 `*.db`、`*.log`、`.workbuddy/` 等）；GitHub 凭据只存在 Windows 凭据管理器里。

**处理**：
- `LICENSE` 版权人改为 GitHub 用户名 `TYUUD`；
- `HANDOVER.md` 中本机用户目录统一替换为 `%USERPROFILE%`，删除对旧 git 用户名的提及；`scripts/make_fonts.py` 示例路径改为 `<字体所在目录>/...`；
- 用 `git filter-branch --tree-filter + --env-filter` 重写全部历史提交：文本做同样替换，作者/提交者统一改为 `TYUUD <TYUUD@users.noreply.github.com>`；
- `git push --force` 更新 `main` 与 `v0.1.0` 标签；重写前先做了本地镜像备份，确认远端 20 个提交、`LICENSE`、`HANDOVER.md`、`scripts/make_fonts.py` 均无旧信息后已删除备份与临时脚本，并在本机执行 `git reflog expire --expire=now --all && git gc --prune=now` 清掉旧对象；
- 仓库级与全局 git config 的 `user.name` / `user.email` 改为 `TYUUD` / `TYUUD@users.noreply.github.com`，避免以后提交再带上本机用户名。

**注意**：GitHub 服务端回收前，旧提交对象（旧 SHA）理论上仍可能按旧 SHA 直接访问，但已没有任何分支、标签或页面链接指向它们；若非常在意，可在 GitHub 支持申请 GC。今后新提交均已使用 `TYUUD` 身份。

---

## 21. 版本迭代规范（v0.1.0 起生效）

**版本号规则（语义化版本 `MAJOR.MINOR.PATCH`）**
- 当前处于 `0.x` 公开测试阶段：`v0.1.0 → v0.2.0 → v0.3.0 …`，**有新功能、界面调整、规则变化就升 MINOR**；只修 bug 升 PATCH（如 `v0.1.1`）。
- 到 `v1.0.0` 后：破坏性变更（数据格式/配置/命令行不兼容）才升 MAJOR，其余升 MINOR / PATCH。
- 已发布的版本标签与 GitHub Release **只增不改**（不移动、不覆盖附件）；要改请发新版本。

**版本号唯一来源**
- `laishilu/__init__.py` 的 `__version__`（`build.py` 自动读取并写入 exe 版本资源与发布包名；`来时路.exe --version` 也读它）。
- 其它需要同步的位置：`CHANGELOG.md` 顶部新增条目、`README.md` / `README.en.md` 的版本徽章与下载文件名（若写死）、`acceptance_report.md`（重跑自动生成）。

**一次发版的标准步骤（Checklist）**
1. 改 `laishilu/__init__.py`：`__version__ = "0.2.0"`。
2. `CHANGELOG.md` 顶部新增一节：`## v0.2.0（YYYY-MM-DD）`，写清新增 / 修复 / 破坏性说明（如无写「无」）。
3. 同步 README / README.en 中出现的版本号与下载文件名（`Laishilu-v0.2.0-win64.zip`）。
4. 工作日志 `.workbuddy/memory/YYYY-MM-DD.md` 追加本轮改动与踩坑。
5. 验收并打包：`python tests/acceptance.py`（须 16/16；新功能要补/改用例）→ `python build.py`。
6. 部署本机：PowerShell 强停 `来时路` → 覆盖 `D:\Laishilu\来时路.exe` → 从快捷方式启动验证（数据在 `D:\Laishilu\data`，不需要动）。
7. 提交：`git add -A && git commit -m "feat: …"`（约定：`feat:` 新功能 / `fix:` 修复 / `docs:` 文档 / `style(ui):` 界面 / `chore(release):` 发版），`git push origin main`。
8. 打新标签：`git tag -a v0.2.0 -m "v0.2.0 <简述> / <summary>"` → `git push origin v0.2.0`。**不要再移动旧标签**。
9. GitHub Release：选标签 `v0.2.0`，写中英双语说明，上传 `release/Laishilu-v0.2.0-win64.zip` 与 `release/SHA256SUMS.txt`（附件文件名只用英文，避免中文被吞）。
10. 本地存档：`D:\Laishilu\archives\v0.2.0\` 放入发布 zip、源码快照（`git archive --format=zip --prefix=Laishilu-v0.2.0/ -o Laishilu-v0.2.0-src.zip v0.2.0`）、本文档副本、`SHA256SUMS.txt`、`ARCHIVE.txt`（记录日期、tag 与提交号）。
11. 同步 `D:\Laishilu\src`：`git fetch origin --force --tags && git reset --hard origin/main`。

**兼容性约定（避免升级弄丢数据）**
- `config.json` 新增键必须在 `DEFAULT_CONFIG` 里给默认值；旧键语义不要改。当前配置文件在 `D:\Laishilu\data\config.json`。
- SQLite 库里已有数据，表结构如需变更必须做兼容迁移（`CREATE TABLE IF NOT EXISTS` / `ALTER TABLE` 补列），不能要求用户删库。
- 归档（`usage_reset_*.db`）、年度快照（`archive/usage_YYYY.db`）、年度报告（`reports/`）的命名与「不覆盖、只读」规则保持不变。
- 红线（§5）每条版本都必须守住；`tests/acceptance.py` 里的 FR-12 静态扫描会在改动引入禁用 API 时直接失败。

---

## 22. v0.1.0 版本存档（冻结）

| 项目 | 内容 |
|---|---|
| 版本 | `v0.1.0`（首个公开版本 / first public release） |
| 冻结时间 | 2026-12-18 02:40（之后 v0.1.0 的任何资产不再改动） |
| Git 对应 | 标签 `v0.1.0` 指向「v0.1.0 存档基线」提交（打标签时 main 的最新提交，含本交接文档；提交号见本机 `D:\Laishilu\archives\v0.1.0\ARCHIVE.txt`） |
| 程序 | `来时路.exe` 15,739,831 字节，SHA256 `2f0030a355e983f1706f6e7a7ee42a82fae366ccfa0e113b77a205f261e0276f` |
| 发布包 | `Laishilu-v0.1.0-win64.zip` 15,568,720 字节，SHA256 `1ded78eca421dd73ee55607ea6c6d010f775258274af6fae9e49bbae371cdb01` |
| 验收 | `tests/acceptance.py` 16/16 PASS（2026-12-18 01:22:56，见 `acceptance_report.md`） |
| 源码与发布页 | 仓库 https://github.com/TYUUD/Laishilu ；标签 https://github.com/TYUUD/Laishilu/tree/v0.1.0 ；发布 https://github.com/TYUUD/Laishilu/releases/tag/v0.1.0 |
| GitHub Release 附件 | `Laishilu-v0.1.0-win64.zip`、`SHA256SUMS.txt`（已上传并验证可下载）；仓库自动提供标签源码 zip/tar.gz |
| 本机存档 | `D:\Laishilu\archives\v0.1.0\`：`Laishilu-v0.1.0-win64.zip`、`Laishilu-v0.1.0-src.zip`（源码快照）、`HANDOVER-v0.1.0.md`（本文档副本）、`SHA256SUMS.txt`、`ARCHIVE.txt` |
| 本机运行基线 | `D:\Laishilu\来时路.exe` + `D:\Laishilu\data\`（便携模式）+ 桌面快捷方式 + 开机自启（见 §3） |
| 已知未决项 | 字体子集是否换全、exe 图标是否重做、是否代码签名（见 §8；都属于后续版本 `v0.2.0+` 的候选） |

**下一版本**：从 `v0.2.0` 开始（按 §21 流程：改 `__version__` → 写 CHANGELOG → 验收 → build → 部署 → commit/push → 新标签 → Release → 本地存档）。v0.1.0 的标签、Release 附件、存档目录只读保留，不再修改。

---

## 23. v0.2.0：排行榜 / 最近记录显示软件真实图标（2026-12-18）

**需求**：用户反馈排行榜只有 1/2/3/4 序号，虽然显示名字但看不出软件是什么，希望显示软件图标。

**实现**
- 新增 `laishilu/icons.py`（纯 ctypes，无第三方依赖）：
  - 图标提取：`PrivateExtractIconsW(exe, 0, 48, 48, ...)` 取 48×48 HICON（失败退回 `SHGetFileInfoW` `SHGFI_ICON|SHGFI_LARGEICON`）→ `GdipCreateBitmapFromHICON` 转保留 alpha 的 GDI+ 位图 → `DestroyIcon`。
  - 路径解析 `resolve_exe(process_name)`：运行中进程快照（`win32.list_processes`，60s 缓存）→ 注册表 App Paths（HKLM/HKCU 及 WOW6432Node，**只读**枚举一次）→ 开始菜单 / 桌面 `.lnk`（Shell COM `IShellLinkW` + `IPersistFile`，只读，只扫一次）；只有磁盘上存在的 exe 才采用。
- `gdiplus.py` 新增 `bitmap_from_hicon()` / `dispose_image()` / `draw_bitmap_round(dc, bmp, x, y, w, h, radius, border, border_w)`（`GdipSetInterpolationMode(7)` HighQualityBicubic + `GdipSetClipPath` 圆角裁剪 + `GdipDrawImageRectI` + 可选描边）；非 Windows 占位。
- 数据：`schema.sql` 新增 `app_paths(process_name PRIMARY KEY, exe_path, updated_at)`（`CREATE TABLE IF NOT EXISTS`，旧库自动迁移）；`storage.set_app_path()` / `storage.app_paths()`；`collector.tick()` 看到前台进程时按 `(process_name -> exe_path)` 内存去重写入（路径变化才再写）；`report.build_report_data()` 的 `top_apps` 增加 `process_name`，`games` 增加 `process_name` / `exe_path`（来自 `game_runs.exe_path`）；`build_dashboard_data()` 的 `recent` 增加 `process_name`。
- `dashboard_ui.py`：`_icon_bitmap(it)` 取图标（`exe_path` → `_app_paths[process_name]` → `icons.resolve_exe()`），缓存 `self._icons[key] = (bmp|None, ts)`（失败 120s 后重试）；`_draw_icon()` 缩放绘制；`_rank_icon()` 替换原 `_rank_badge()`：有图标画 24px 圆角图标，否则 `_monogram_badge()` 画名称首字徽标（前三名保留金/蓝渐变）；最近记录行首由分类圆点改为 18px 图标（无图标回退圆点）。`_cleanup()` 调 `_clear_icons()` 释放 GDI+ 位图；`refresh()` 同时加载 `app_paths` 与 `game_runs.exe_path`。
- 合规：`icons.py` 只读枚举 HKLM App Paths（无需管理员、不写注册表）；FR-12 静态扫描改为：仅 `icons.py` 允许出现 `HKEY_LOCAL_MACHINE`，且该文件不得出现 `SetValue / CreateKey / KEY_SET_VALUE / KEY_WRITE / DeleteKey`。
- 验收：FR-15 增加图标断言（源码入口 + 真实 `explorer.exe` 提取位图 + `app_paths` 读写）；16/16 PASS。

**实测**：本机真实数据截图（`assets/dashboard.png` 已更新）中 WorkBuddy / Microsoft Edge / 文件资源管理器 / 截图工具 / QQ / 崩坏：星穹铁道 均显示真实图标；`HYP.exe`（米哈游启动器）等解析不到路径的显示首字「米」徽标。首次解析约 0.7s（含开始菜单扫描），之后走缓存。

**版本与产物**：`__version__ = 0.2.0`；exe 15,756,067 字节 SHA256 `1bef26dc7c49c4d1f86e917404dc9dc8b29201b6beaa9f344c6b9bd65f3d0b6d`；`Laishilu-v0.2.0-win64.zip` 15,585,046 字节 SHA256 `dd40a77df7ff7932472a4ec3b85e01230be5fca53bf07f3805347fcc9861b298`。已部署到 `D://Laishilu//来时路.exe` 并启动验证（`D://Laishilu//data//usage.db` 已自动建 `app_paths` 表并写入记录）。
