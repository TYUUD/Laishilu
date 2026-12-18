<p align="center">
  <img src="assets/laishilu.png" alt="来时路" width="112">
</p>

<h1 align="center">来时路</h1>

<p align="center">记录你走过的每一步 —— Windows 电脑使用习惯记录与年度总结</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-v0.3.0-2c5364">
  <img alt="python" src="https://img.shields.io/badge/Python-3.11%2B-3776ab">
  <img alt="platform" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4">
  <img alt="deps" src="https://img.shields.io/badge/runtime%20deps-none-success">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-green">
</p>

<p align="center"><b>简体中文</b> | <a href="README.en.md">English</a></p>

> **关于本项目 / About this project**
>
> **中文**：这是「来时路」的当前版本 v0.3.0（首个公开版本 v0.1.0 已冻结存档）。作者本人完全不会写代码，一行代码都没有亲手写过，全部由 AI（WorkBuddy）生成——只是一时心血来潮做出来玩，顺便开源给有需要的人。看到问题或想加功能，欢迎提 Issue / PR，回复可能比较慢，请多包涵。
>
> **English**: This is the current release (v0.3.0) of Laishilu (v0.1.0 was the first public release and stays archived). The author does not write code at all — every line was produced with AI assistance (WorkBuddy) — and built it on a whim out of curiosity, sharing it in case it is useful to someone else. Issues, suggestions and pull requests are very welcome; please be patient if replies are slow.

> 自带软件内主界面，打开就能看到已经记录的数据；开机自启、托盘常驻、零管理员权限；所有数据只存在本机一个 SQLite 文件里，年底自动生成静态 HTML 年度报告并自动归档，全程不需要手动保存。设置里可以查看数据位置、更改存档位置、一键重置并开一份新存档。

## 它能做什么

- **软件内主界面**：打开软件就能看到已记录的数据——活跃时长、使用过的软件、**软件使用排行**、独立的**游戏排行榜**、分类占比、最近记录、活跃时段分布，排行榜与最近记录行首显示软件 / 游戏真实图标（直接读取 exe 内嵌图标，按原图形状显示、不套框，每行一张独立小卡片，纯本地）；排行榜每行右侧同时显示**使用时长**（前台在用）与**开启时长**（软件开着，含挂机 / 后台）；支持「今日 / 本周 / 本月 / 今年」切换，前台每 5 秒自动刷新（只重绘有变化的面板；在后台只记录不刷新，切回前台立刻刷新一次），底部有「刷新」按钮可手动立即刷新，关掉窗口后继续在托盘安静记录。窗口可自由拖拽缩放 / 最大化，布局随窗口尺寸与显示器 DPI 自适应；所有圆角卡片、徽标、圆点、柱状图、勾选标记都用 GDI+ 矢量抗锯齿路径直接绘制（任意尺寸重绘都清晰），文本用 GDI ClearType 渲染并内置思源黑体（Laishilu Sans，SIL OFL 1.1）。「来时路」自身不计入任何统计与排行榜，只在左下角单独显示自身时长。**设置页整合在主界面同一个窗口内**，点底部「设置」切换，右上角「← 返回主页面」。
- **记录软件使用时长**：前台窗口轮询（默认 5 秒），记下每个软件用了多久、开了多少次、分到哪类（办公 / 学习 / 浏览 / 通讯 / 影音娱乐 / 游戏 / 其他）。
- **只统计你认识的软件**：系统壳组件、输入法、锁屏、后台服务默认不统计；UWP 应用还原成真实名称；文件资源管理器只算文件夹窗口。
- **游戏识别**：前台游戏按「`games.json` → 识别目录 → Steam/Epic 本地清单 → 内置名单 → 安装路径」识别游戏名和平台（Steam / Epic / WeGame / GOG / Xbox / Ubisoft / EA / 独立），并额外记录游戏**后台运行时长**。
- **空闲 / 锁屏 / 睡眠不计活跃**：空闲超过 5 分钟（可配）的时段记入 `idle_sec`，锁屏和睡眠不产生活跃时长。
- **联网校时**：启动时和每 24 小时按 NTP → HTTPS → 本机时钟顺序校准时间基准（只校准本工具，不改 Windows 系统时间），结果写入 `sync_log`。
- **年度总结自动生成**：12/31 00:00 生成截至 12/30 的预览版，次年 1/1 00:05 生成全年完整版；到点没开机则下次启动自动补生成；**已有报告绝不覆盖**。
- **自动归档与备份**：跨年首次运行自动生成只读整库快照 `archive/usage_YYYY.db`；每天自动 gzip 备份 `usage.db`，保留最近 14 份。设置里可随时**重置数据**：旧记录归档为只读新存档并显示存档路径，然后从空白重新记录；**存档位置**也可自定义（默认在数据目录下，不在安装目录里）。
- **识别库每 30 天在线同步**：下载公开目录、回填历史未识别记录；可选上传去重后的未知进程名（请求体只有进程名）。
- **开机自启先询问，绝不偷偷开启**：首次启动弹出提示说明会开机启动，询问「是 / 否」，**默认高亮「否」**；主界面「设置」页或托盘右键「设置…」里可随时开关并查看对应说明。

## 快速开始

### 方式一：直接用打包好的 exe（推荐）

1. 下载 Release 里的 `Laishilu-v0.3.0-win64.zip` 并解压，把 exe 放到固定目录（例如 `D:\Laishilu\`）再运行——之后移动 exe 需要在设置里重新保存一次开机自启；
2. 双击 `来时路.exe` —— 没有安装向导、没有控制台窗口，启动后直接打开**软件内主界面**，看到已经记录的数据；
3. **首次运行会弹出提示**：说明「随 Windows 开机自动启动」的含义并询问是 / 否，**默认按钮是「否」（高亮）**，直接回车不会误开。选「是」才写入当前用户启动项（`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`，无需管理员）；选「否」则什么都不改，下次启动不再重复询问；
4. 之后在主界面底部「设置」或托盘右键 →「设置…」里随时可以修改（设置页在主界面同一个窗口内，右上角「← 返回主页面」，见下图）。

托盘图标：**左键单击 / 双击打开主界面**；右键菜单可「打开主界面」「暂停采集 / 恢复采集」「打开年度报告」「打开数据目录」「设置…」「退出」。主界面关掉后程序仍留在托盘继续记录；**再次双击 `来时路.exe` 不会开第二个实例，而是把已在运行的主界面带到前台**。开机自启（带 `--background`）启动时不会弹主界面，只在托盘安静运行。Windows 11 默认把新托盘图标收进右下角 `^` 隐藏区，需要常显可把它拖到任务栏上。

软件内主界面（数据来自本机 `usage.db`；图中为本机真实记录 + 几款演示游戏数据，用于展示游戏排行榜）：

<p align="center">
  <img src="assets/dashboard.png" alt="软件内主界面" width="760">
</p>

主界面内容（浅灰底 + 白色圆角卡片：细边框、轻投影、深色粗标题、蓝色主强调 + 琥珀橙高亮）：

- 顶部：深色品牌 + 灰色副标题 + 状态胶囊（绿色「正在记录」/ 琥珀色「已暂停」）+ 分段控件时间范围切换「今日 / 本周 / 本月 / 今年」（选中项白底药丸、深色加粗）；
- 4 个指标卡：活跃时长（蓝色数字）、使用过的软件、游戏时长、空闲未计入；
- **软件使用排行**（Top 6，不含游戏；每行一张独立的白色小卡片：白底 + 细描边 + 圆角 + 行间留白，左侧 28px 软件真实图标（直接读 exe 内嵌图标、按原图形状显示，取不到用名称首字徽标），中间两行文字——上方名称、下方分类标签，右侧时长；不画进度条）与**游戏排行榜**（Top 6，按前台游玩时长，同样的卡片行样式，下方显示平台标签）；
- 时间花在哪（分类占比堆叠条 + 图例）；
- 最近记录（所选区间内最新 6 条：会话每行一张小卡片——24px 软件图标 + 两行文字（名称 + 开始时间）+ 右侧时长，当前正在进行的会话标绿色「进行中」胶囊；挂机 / 后台区间作为单独的行出现，时间写区间、右侧是「挂机」或「后台」标签，不计入使用时长）、活跃时段分布（0–23 时柱状图，当前小时橙色高亮，右上角琥珀色「峰值」胶囊）；
- 左下角白色胶囊：**来时路自身**的记录时长（自身不进排行榜，也不计入任何指标）；
- 底部：统计区间 + 白色药丸按钮「刷新」「数据目录」「设置」（「刷新」立即把当前进度落库并刷新界面；「设置」在同一个窗口内切到设置页）；年度报告可从托盘右键「打开年度报告」打开。
- 刷新策略：前台每 5 秒自动刷新，数据或状态没变化时不查库，有变化也只重画并局部上屏发生变化的面板；窗口在后台 / 不可见 / 最小化时只记录不刷新，回到前台立刻刷新一次；整帧画在离屏位图上，不会看到重绘闪烁；数据只保存在本机。
- **可拖拽缩放 / 最大化**：宽窗口为两行卡片（上：软件排行 | 游戏排行；下：分类占比 | 时段分布 | 最近记录），拖窄后自动切换为三行紧凑布局（最近记录通栏）；卡片内行数、柱状图都随尺寸重排；超大屏（最大化）内容区限宽 1440 居中显示；默认窗口 1120×900，最小尺寸 860×700。
- **清晰不糊（真矢量）**：声明 Per-Monitor V2 DPI 感知，按显示器 DPI 缩放；圆角卡片、数字徽标、圆点、柱状图、勾选标记全部用 GDI+ 抗锯齿路径**按当前尺寸实时绘制**（不是位图放大，也没有位图超采样缩回），任意窗口大小 / 高分屏下边缘都平滑；文本用 GDI ClearType + 内置思源黑体渲染，小字也清晰锐利。

首次启动的询问弹窗（默认按钮是「否」，带蓝色高亮边框）：

<p align="center">
  <img src="assets/prompt.png" alt="首次启动询问" width="420">
</p>

<p align="center">
  <img src="assets/settings.png" alt="设置页（整合在主界面窗口内）" width="760">
</p>

设置页在主界面**同一个窗口**内（不单独开窗口），右上角「← 返回主页面」回到数据页；所有修改**立即生效并保存**：

- **开机自动启动**：点一下勾选框即注册 / 移除开机自启；下方提示文字会跟着勾选状态变化，说明开启/关闭后的具体行为（只写当前用户启动项、不需要管理员权限、不上传数据、关闭后已记录数据不受影响）。
- **数据位置**：显示当前数据目录（默认 `%LOCALAPPDATA%\Laishilu`；exe 同级有 `data` 目录时为便携模式，显示该目录），点「打开文件夹」直接在资源管理器里打开。
- **存档位置**：显示存档目录（默认 `<数据目录>\archive`，不在安装目录里），可点「打开」查看，或点「更改…」改到任意文件夹；之后的重置归档、跨年归档都存到这里。
- **重置数据…**：先弹确认框，写明会**开一份新存档**以及新存档的完整路径（`usage_reset_<时间戳>.db`，只读、不覆盖已有文件）；确认后把当前记录归档成这份新存档，当前库清空、从空白重新记录，已生成的年度报告和设置不受影响。
- **字体大小**：三档「小 / 中 / 大」（相对原始字号 1.12 / 1.24 / 1.36 倍），默认「中」；点一下立即生效并保存到 `config.json`（`ui_font_size`），主界面与设置页的所有文字一起缩放。

打包版命令行开关（窗口程序无控制台输出，但会生效；正常使用不需要它们，开机自启请在弹窗或「设置」里操作）：

```bat
来时路.exe --install-autostart      :: 手动注册开机自启（指向当前 exe）
来时路.exe --uninstall-autostart    :: 手动取消开机自启
来时路.exe --autostart-status       :: 查看自启状态
来时路.exe --background            :: 启动后不打开主界面，只在托盘安静运行（开机自启使用）
来时路.exe --tick-once              :: 采集一次 + 调度一次后退出（调试，不弹询问）
来时路.exe --data-dir D:\LaishiluData  :: 指定数据目录
```

> 首次运行 SmartScreen 可能提示“未知发布者”，选择「更多信息 → 仍要运行」即可（exe 未做代码签名）。

### 方式二：从源码运行

需要 Python 3.11+（仅标准库，无需 `pip install` 任何运行时依赖）。

```bat
:: 正常启动（打开主界面 + 托盘常驻，无控制台窗口）
pythonw run.py

:: 只在托盘安静运行，不打开主界面
python run.py --background

:: 调试：前台运行，Ctrl+C 退出
python run.py --no-tray

:: 调试：采集一次 + 执行一次调度后退出
python run.py --tick-once

:: 注册 / 查看 / 取消开机自启
python -m laishilu.install
python -m laishilu.install --status
python -m laishilu.install --uninstall

:: 跑验收（FR-01 ~ FR-16）
python tests/acceptance.py
```

## 数据目录

优先级：`--data-dir` 参数 > 环境变量 `LAISHILU_DATA_DIR` > **exe 同级 `data` 目录（便携模式）** > 默认 `%LOCALAPPDATA%\Laishilu\`（从旧代号 `UsageTracker` 目录升级时首次运行会自动复制迁移）。

便携模式：把 `来时路.exe` 放到任意位置（如 `D:\Laishilu\来时路.exe`），并在同级新建 `data` 文件夹，数据（`usage.db`、配置、备份、存档、报告、日志）就全部存在那里，不占 C 盘用户目录；exe 本身在哪里数据就在哪里。

```
usage.db          主库（持续写入，WAL 模式）
config.json       配置（缺失键自动用默认值）
games.json        自定义游戏映射（可选，自己新建）
archive/          usage_2026.db … 每年初自动生成的只读归档快照
                  usage_reset_<时间戳>.db … 「重置数据」时生成的只读新存档（可在设置里改存档位置）
reports/          年度总结_2026_截至12-30.html、年度总结_2026.html …
backups/          usage-YYYY-MM-DD.db.gz 每日备份（默认保留 14 份）
logs/             laishilu.log 滚动日志（5 × 1MB）
```

占用空间参考：数据库约 10–30MB/年，每日备份约 100MB 上下，年度归档每年一份（累计整库），HTML 报告每份不到 300KB；第一年合计约 100–200MB。机械硬盘完全够用：会话先内存累积，每 30 秒（可配）合并写一次，磁盘几乎一直空闲。

## 采集规则

- 每 5 秒（可配）看一次前台窗口，记录 `app_name / process_name / pid / window_title / start_ts / end_ts / duration_sec / idle_sec / category / game_name`。
- **不统计自己**：主界面 / 设置页在前台时，自身会话以固定身份「来时路」记录（只用于左下角「来时路自身」时长胶囊），不进入年度报告与主界面的任何统计 / 排行榜 / 最近记录。
- **会话身份不含窗口标题**：同一进程同一应用内标题变化（视频进度、未读数）只更新标题，不拆会话。
- **空闲**：`GetLastInputInfo` 超过 300 秒（可配）判定空闲，不计入使用时长；恢复输入后开新会话。空闲期间前台软件仍在开着，记为一段**挂机区间**（`usage_marks.kind = 'idle'`，从真正无输入那一刻算起），只计入开启时长。
- **锁屏 / 睡眠**：锁屏（`OpenInputDesktop` 失败）与睡眠（tick 间隔异常跳变）不计入使用时长，醒来后开新会话；锁屏期间的软件记为挂机区间，睡眠期间既不算使用也不算开启。
- **后台运行**：每 10 秒扫描一次进程，仍在运行且不在前台的软件即使没在使用也记为**后台区间**（`usage_marks.kind = 'background'`），只算开启不算使用；该软件回到前台时后台区间结束、开始计使用时长。后台区间只记**用户认得的软件**——以前进过前台用过的软件（QQ / 微信 / 浏览器 / 启动器等）或当前有可见窗口的软件；驱动服务、系统组件和后台辅助进程（如 `storedesktopextension.exe`、`win32-x64.exe`、`crashpad_handler.exe`、`WebView2` 等）一律不记、也不出现在最近记录里。游戏的后台运行由 `game_runs` 单独记录，「来时路」自身不写区间。
- **使用时长与开启时长**：使用时长 = 前台且未空闲的活跃时间；开启时长 = 使用时长 + 挂机区间 + 后台区间。主界面排行榜每行同时显示两者，年度报告软件榜有「开启时长」列，KPI 的「空闲未计入」含挂机区间。
- **只统计看得懂的软件**：系统壳组件（搜索、开始菜单、输入法、锁屏、任务栏等）在排除名单；`C:\Windows\` 下的进程默认不统计，仅放行记事本/计算器/画图/终端等用户主动打开的工具；UWP 应用（设置、计算器、照片等）会被还原成真实应用名；文件资源管理器只算文件夹窗口，不算桌面停留。
- **游戏**：前台游戏按「`games.json` → 识别目录 → Steam/Epic 本地清单 → 内置名单 → 安装路径（`steamapps\common`、`WeGameApps` 等）」识别游戏名和平台；同时每 10 秒扫描进程，`game_runs` 表额外记录游戏**后台运行时长**（挂机、加载、启动器），前台游玩时长仍以 `usage_events` 为准。Steam/Epic/WeGame 等启动器本身算软件不算游戏。
- **精度**：会话结束时间取「检测到切换/空闲/锁屏的那个 tick」，误差 ≤ 1 个轮询周期（默认 5 秒）。首次校时若时钟有跳变，正在进行的会话会被截断/顺延，最多差一个偏移量，之后自愈。

## 年度报告与归档

| 时点（本地时区） | 动作 | 文件 |
|---|---|---|
| 每天 | 备份 `usage.db`（gzip），保留最近 14 份 | `backups/usage-YYYY-MM-DD.db.gz` |
| 12/31 00:00 | 生成预览版，统计 1/1–12/30 | `reports/年度总结_2026_截至12-30.html` |
| 次年 1/1 00:05 | 生成完整版，统计全年（含 12/31） | `reports/年度总结_2026.html` |
| 跨年首次运行 | 用 SQLite backup API 生成整库冻结快照并设只读 | `archive/usage_2026.db` |
| 设置 →「重置数据…」 | 把当前记录归档为只读新存档，当前库清空重新记录 | `<存档位置>/usage_reset_YYYYMMDD-HHMMSS.db` |

- 到点时没开机 → 下次启动自动**补生成**（归档、预览、完整版都会补）。
- **绝不覆盖已有报告**：目标文件已存在则跳过；手动重复生成时另存为 `..._重生成_YYYYMMDD-HHMMSS.html`。
- 报告单文件、内嵌 CSS/SVG、无脚本、无外链，离线可看；默认只展示应用名，不展示窗口标题。

报告内容：年度活跃时长 / 活跃天数 / 使用过的软件数 / 玩游戏时长 / 空闲时长 / 会话数、月度趋势、分类占比、每小时活跃分布、星期分布、软件 Top 15、游戏榜（前台游玩、后台运行、平台、启动次数）、未识别清单。样例见 [demo/年度总结_2026_演示.html](demo/年度总结_2026_演示.html)。

## 配置（config.json 常用项）

| 键 | 默认 | 说明 |
|---|---|---|
| `poll_interval_sec` | 5 | 前台轮询间隔 |
| `flush_interval_sec` | 30 | 进行中会话 / 标记区间 / 游戏运行的落库刷新间隔 |
| `idle_threshold_sec` | 300 | 空闲阈值（超过后结束使用计时，转记挂机区间） |
| `game_scan_enabled` / `game_scan_interval_sec` | true / 10 | 后台进程扫描（游戏运行 + 后台区间标记） |
| `exclude_processes` | 系统壳组件列表 | 追加不统计的进程名（小写） |
| `allowed_system_tools` | 记事本/计算器/终端等 | `C:\Windows\` 下放行的工具 |
| `extra_exclude_path_contains` | [] | 路径包含这些片段的进程不统计 |
| `backup_retention` / `backup_gzip` | 14 / true | 备份保留份数 / 压缩 |
| `timesync_interval_hours` | 24 | 校时间隔 |
| `ntp_servers` / `https_time_urls` | 阿里 NTP、Windows NTP、pool；百度、腾讯 | 校时源 |
| `catalog_sync_interval_days` | 30 | 识别库在线同步间隔 |
| `catalog_url` | "" | 公开识别目录 JSON 地址（只下载，不带本机数据） |
| `lookup_url` | "" | 上传未知进程名并取回识别结果的接口地址（留空则不上传） |
| `log_level` | INFO | 日志级别 |

## 自定义游戏（games.json）

```json
{
  "MyGame.exe": "我的游戏",
  "OtherGame.exe": { "name": "另一个游戏", "platform": "Steam" }
}
```

键是进程名（不区分大小写），值是游戏名或 `{name, platform}`。保存后重启程序生效；不想重启可直接写进 `catalog_entries` 或等识别库同步回填。

## 识别库在线同步（隐私说明）

每 30 天（`catalog_sync_interval_days`）在启动时执行一次，断网/超时/报错一律静默跳过并记 `sync_log`，不阻塞启动：

1. **下载目录**（`catalog_url`）：`GET` 返回 JSON，例如
   `{"entries": {"mysterytool.exe": {"name": "神秘工具", "category": "work"}}}`，合并进 `catalog_entries`。
2. **上传未知进程名**（`lookup_url`，可选）：从历史 `usage_events` 里取出 `app_name == process_name` 的未识别记录，去重后 `POST`：
   `{"client": "Laishilu/0.1", "processes": ["MysteryTool.exe"]}`
   响应格式同目录（`{"results": {...}}` / `{"entries": {...}}` / 扁平字典均可）。**请求体只有进程名**，不含窗口标题、使用时长、路径或任何使用记录。
3. **回填历史**：同步成功后把历史记录里原来的 `xxx.exe` 更新为正确软件名/游戏名/分类。

> 说明：目前没有现成的公共网站提供「上传进程名→返回软件名」的免费接口，`lookup_url` 默认留空，即只下载不上传；填入你自己的接口地址后才会真正上传。真正覆盖大多数识别的是本地能力：exe 版本信息、Steam/Epic 本地清单、内置名单。

## 红线（验收 FR-12 静态扫描保证）

- 不上传窗口标题、使用时长、使用记录；仅向配置的 `lookup_url` 上传去重后的未知进程名。
- 不弹保存对话框、不修改 Windows 系统时间、不申请管理员权限（只写 HKCU Run）。
- **不会自动开启开机自启**：首次启动只询问（默认「否」），选「是」才注册。
- 不覆盖已有年度报告 / 已有归档。
- 运行时只用 Python 标准库，无第三方运行时依赖。

## 验收

`python tests/acceptance.py` 逐条运行 FR-01 ~ FR-16，全部通过。测试使用可注入的假时钟 / 假 Win32 后端 / 临时数据目录，不会改动真实系统设置；托盘与主界面（含设置页）用例会真实创建窗口后立即关闭。

| 编号 | 验收项 | 编号 | 验收项 |
|---|---|---|---|
| FR-01 | 开机自启（HKCU Run，无管理员） | FR-08 | 跨年自动归档快照 |
| FR-02 | 联网校时与回退 | FR-09 | 跨年生成 / 补生成 / 不覆盖 |
| FR-03 | 前台窗口 10 秒内落库 | FR-10 | 报告指标与 SQL 聚合一致 |
| FR-04 | 空闲 / 后台标记：不计使用时长但记开启时长（挂机 5 分钟起标、后台进程标后台区间） | FR-11 | 托盘暂停 / 恢复 / 打开报告 / 退出 |
| FR-05 | 锁屏 / 睡眠不记录 | FR-12 | 硬性限制静态检查 |
| FR-06 | 游戏前后台与平台识别 | FR-13 | 识别库自动同步与回填 |
| FR-07 | 每日自动备份与轮转 | FR-14 | 首次弹窗询问开机自启（默认「否」）+ 设置界面开关与提示 |
| FR-15 | 主界面展示已记录数据、区间切换、按钮（刷新 / 数据目录 / 设置）与前后台刷新（后台只记录不刷新，切前台立刻刷新）、手动刷新、挂机 / 后台标记行、开启时长；可缩放自适应布局、GDI+ 矢量抗锯齿、内置思源黑体、排除自身、游戏排行榜、软件图标显示；离屏帧缓存只重绘变化面板 | FR-16 | 设置页（整合在主界面窗口内）：数据位置显示与打开、存档位置可更改、重置数据（提示新存档路径并归档为只读新存档）、字体大小可调（小/中/大，默认中） |

## 目录结构

```
run.py                      入口（源码运行时开机自启指向这里，用 pythonw 启动无黑窗）
build.py                    打包脚本：PyInstaller 单文件 exe → release zip + SHA256
assets/laishilu.ico|png     应用图标（dashboard.png 主界面截图；prompt.png / settings.png 为自启弹窗与设置页截图）
scripts/make_icon.py        用 Pillow 生成图标（仅打包时使用）
scripts/make_fonts.py       生成内置思源黑体子集（仅维护字体时使用，需要 fonttools）
scripts/make_shortcut.py    用 Shell COM（ctypes）生成 Windows 桌面快捷方式 .lnk
README.en.md                英文说明文档（English documentation）
LICENSE                     MIT 许可证
laishilu/
  config.py                 默认配置、数据目录与可自定义存档目录、config.json 读写
  schema.sql / db.py        表结构、连接、meta 辅助
  timesync.py               NTP → HTTPS → 本机时钟回退（只校准本工具时间基准，不改系统时间）
  win32.py                  前台窗口 / 空闲 / 锁屏 / 进程列表 / exe 版本信息（ctypes）
  catalog.py                识别库：内置名单 + games.json + 平台清单 + 版本信息 + 30 天在线同步
  collector.py              前台会话状态机 + 空闲/锁屏/睡眠 + 进程扫描（后台游戏运行 + 挂机/后台区间标记）
  storage.py                事件写入、每日 gzip 备份 + 轮转、年度只读归档快照、重置归档（新存档）
  scheduler.py              每日备份、跨年归档、12/31 预览、1/1 完整版、补生成、不覆盖
  report.py                 SQL 聚合 + 单文件 HTML（内嵌 CSS/SVG，无外链）
  tray.py                   托盘图标与右键菜单（ctypes Win32）
  dashboard_ui.py           软件内主界面 + 设置页：GDI+ 矢量抗锯齿绘制、GDI ClearType 文本、可缩放自适应布局、DPI 感知（ctypes Win32）
  gdiplus.py                GDI+ 平面 API 最小封装：抗锯齿圆角矩形 / 圆 / 折线（系统自带 gdiplus.dll）
  fonts.py                  私有加载内置思源黑体（Laishilu Sans，SIL OFL 1.1），失败回退系统字体
  fonts/                    内置字体 LaishiluSans-{Regular,Medium,Bold}.otf + OFL.txt + 说明
  settings_ui.py            首次启动开机自启询问弹窗 + 确认框 / 提示框 / 选择文件夹对话框封装（ctypes Win32）
  app.py                    服务组装 + 命令行入口
  install.py                开机自启注册/注销（HKCU Run）
  seed.py                   示例假数据 + 整年演示数据生成器
tests/acceptance.py         FR-01 ~ FR-16 验收脚本
demo/年度总结_2026_演示.html  用演示数据生成的报告样例
```

## 自己打包

```bat
python -m pip install pyinstaller pillow   :: 仅打包时需要
python build.py                            :: 生成 dist\来时路.exe 和 release\Laishilu-v0.3.0-win64.zip
```

`build.py` 会把 `laishilu/schema.sql` 打进单文件 exe，写入版本资源（产品名「来时路」、版本 0.3.0），并生成 `release/SHA256SUMS.txt`。

## 推到 GitHub

本仓库已托管在 GitHub：[TYUUD/Laishilu](https://github.com/TYUUD/Laishilu)，发布页：[Releases](https://github.com/TYUUD/Laishilu/releases)（当前最新 `v0.3.0`；`v0.2.0` / `v0.1.0` 作为历史版本保留）。

发新版本的步骤：

```bat
python build.py                 :: 生成 dist\来时路.exe 与 release\Laishilu-v<版本>-win64.zip、SHA256SUMS.txt
git add -A && git commit -m "release: v<版本>"
git tag -a v<版本> -m "v<版本>"
git push origin main && git push origin v<版本>
```

然后在 GitHub 仓库页面 **Releases → Draft a new release**，选择新标签，把 `release/Laishilu-v<版本>-win64.zip` 和 `release/SHA256SUMS.txt` 作为附件上传即可。发布包里的 zip 文件名用英文（`Laishilu-…`），因为 GitHub 上传附件时会丢掉中文文件名。

## 版本记录

见 [CHANGELOG.md](CHANGELOG.md)。

## 许可

- 代码以 [MIT License](LICENSE) 开源。
- 内置字体 **Laishilu Sans** 是思源黑体（Source Han Sans / Noto Sans CJK）的子集，遵循 [SIL Open Font License 1.1](laishilu/fonts/OFL.txt)。
- 英文文档见 [README.en.md](README.en.md)。
