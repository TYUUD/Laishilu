<p align="center">
  <img src="assets/laishilu.png" alt="来时路 (Laishilu)" width="112">
</p>

<h1 align="center">来时路 · Laishilu</h1>

<p align="center">Every step you took, recorded locally — a Windows usage tracker with an in-app dashboard and an annual HTML report.</p>

<p align="center">
  <a href="README.md"><b>简体中文</b></a> | <b>English</b>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/source-v0.4.8-d36037">
  <img alt="python" src="https://img.shields.io/badge/Python-3.11%2B-3776ab">
  <img alt="platform" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4">
  <img alt="deps" src="https://img.shields.io/badge/runtime%20deps-none-success">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-green">
</p>

> **About this project / 关于本项目**
>
> **EN** — This page describes the v0.4.8 source code, and the matching Windows executable is available from GitHub Releases. The first public release, v0.1.0, remains archived. I don't write code at all — every line was produced with AI assistance (WorkBuddy). I built it on a whim out of curiosity, and I'm sharing it in case it's useful to someone else. Issues, suggestions and pull requests are very welcome; please be patient if replies are slow.
>
> **中文** — 本页介绍「来时路」v0.4.8 源码，对应的 Windows 可执行版本已在 GitHub Releases 发布。首个公开版本 v0.1.0 已冻结存档。作者本人不会写代码，一行代码都没有亲手写过，全部由 AI（WorkBuddy）生成，只是一时心血来潮做出来玩，顺便开源给有需要的人。欢迎提 Issue、建议或 PR，回复可能比较慢，请多包涵。

## Features / 功能

- **In-app dashboard**: open the app to see what has already been recorded — active time, apps used, **app usage ranking**, a separate **games ranking**, category share, recent sessions, and hourly activity (rankings and recent sessions show each app's / game's real icon read from its exe and drawn as-is, with no frame or progress bar — every row is its own white card with a thin border, rounded corners and spacing between rows: icon on the left, two lines of text in the middle (name on top, category/platform tag or start time below) and the duration on the right; purely locally); each ranking shows Top 15, recent sessions show the latest 50 entries with exact duplicates merged, and a thin scrollbar appears at the side when a list overflows (mouse wheel or dragging the thumb both work); hovering a card tints its background slightly grey, and **right-click an identifiable entry to rename it** in a dialog where you can give it a new name and pick a tag (a built-in one or your own custom tag; choosing "游戏" counts it in the games ranking) — the name and tag are saved to the local recognition list and applied to matching history and charts, and custom tags are kept so the next rename can pick them straight away; each ranking row shows **used time** (foreground, not idle) and **open time** (app running, including idle / background) on the right); switch between Today / This Week / This Month / This Year. Refreshes every 5 s while in the foreground, redrawing only the panels that changed; when the window is in the background it only records (no refresh) and refreshes immediately once when brought back to the foreground; a bottom "刷新" button refreshes manually at any time; keeps recording in the tray after the window is closed. Resizable and maximizable; layout adapts to window size and monitor DPI. All rounded cards, badges, dots, bars and check marks are drawn as GDI+ anti-aliased vector shapes; text uses GDI ClearType with a bundled Source Han Sans subset (Laishilu Sans, SIL OFL 1.1). The app does not rank itself — its own time appears only in a small pill at the bottom-left. Settings live in the **same window** (bottom "设置" button, top-right "← 返回主页面" to go back).
- **Tracks app usage**: foreground window polling (5 s by default) records how long each app was used, how many times it was opened, and its category (productivity / study / browsing / communication / entertainment / game / other); WorkBuddy, Adobe Photoshop / Illustrator and similar tools default to "生产力" (productivity).
- **Only counts apps you actually understand**: shell components, IMEs, lock screen and background services are excluded; UWP apps are resolved to real names; File Explorer only counts folder windows.
- **Renaming apps with shared process names** such as `launcher.exe` or `game.exe` updates only records with the same executable path. If a ranking combines multiple paths, right-click the specific entry in Recent Sessions. Database upgrades preserve the names and durations of older records with no path.
- **Game detection**: foreground games are identified via `games.json` → catalog → local Steam/Epic manifests → built-in list → install path, and platform (Steam / Epic / WeGame / GOG / Xbox / Ubisoft / EA / standalone); background run time is recorded separately.
- **Idle / lock / sleep are not used time**: idle > 5 min (configurable) goes to `idle_sec`; lock screen and sleep add no active time. If the idle / lock check API occasionally fails, the time is conservatively not counted as used time and a rate-limited warning is logged; recording continues automatically once the API recovers. While idle or locked the foreground app is still running, so the time is recorded as an **idle mark** (`usage_marks.kind = 'idle'`, starting from the moment input actually stopped) that counts toward **open time** only.
- **Background running**: every 10 s running processes are scanned; apps that are not in the foreground are recorded as **background marks** (`usage_marks.kind = 'background'`), counted toward open time only. When the app returns to the foreground the mark ends and used time resumes. Only **user-recognizable software** gets background marks: apps that have been in the foreground before (QQ / WeChat / browsers / launchers…) or apps that currently own a visible window; driver services, system components and helper processes (e.g. `storedesktopextension.exe`, `win32-x64.exe`, `crashpad_handler.exe`, `WebView2`) are never recorded and never show up in recent sessions. Multiple processes of the same app (e.g. a launcher's main and helper processes) are merged into a single background mark, so open time is never double-counted; helper components inside a game's install directory (embedded browser, anti-cheat, crash reporter…) are treated as part of the game and never recorded on their own. Games keep using `game_runs` for background run time; the app itself never writes marks.
- **Used time vs open time**: used time = foreground and not idle; open time = used time + idle marks + background marks. Both are shown in the ranking rows, the annual report's app table has an "开启时长" column, and the "空闲未计入" KPI includes idle marks.
- Recent sessions list idle / background marks as separate rows (time range + amber "挂机" or grey "后台" tag, not counted as used time).
- **Time sync**: calibrates its own clock baseline on startup via NTP → HTTPS → local clock fallback, then checks every 5 minutes whether another sync is due (never changes the Windows system clock); results go to `sync_log`. Durations are driven by the monotonic clock, so a backward jump, forward jump or time-sync offset change never alters accumulated time; ongoing intervals are shifted onto the new timeline as a whole.
- **Annual summary**: preview on Dec 31 00:00 (through Dec 30) and full report on Jan 1 00:05; missed runs are generated on the next launch; **existing reports are never overwritten**.
- **Auto archiving & backups**: a read-only full-DB snapshot `archive/usage_YYYY.db` is created on the first run of a new year; daily gzip backups of `usage.db` are kept (14 by default). In Settings you can **reset data**: the old records are archived as a read-only new archive (its full path is shown), then recording restarts from an empty database; the **archive folder** can be changed to any folder.
- **Catalog sync every 30 days**: a background thread checks the due status after startup, downloads a public catalog and backfills previously unknown records; optionally uploads deduplicated unknown process names only (the request body contains nothing but process names).
- **Autostart asks first, never silently enabled**: on first launch a dialog explains autostart and asks Yes / No with **"否" (No) highlighted by default**; it can be toggled anytime in Settings or from the tray menu.

## Quick start / 快速开始

### Option 1: use the packaged exe (recommended) / 方式一：直接用打包好的 exe

1. Download the Windows ZIP from [Releases](https://github.com/TYUUD/Laishilu/releases) and extract it; put the exe in a fixed folder (e.g. `D:\Laishilu\`) and run it. If you move the exe later, re-save the autostart setting in Settings. / 下载 Release 里的压缩包并解压，把 exe 放到固定目录（例如 `D:\Laishilu\`）再运行；之后移动 exe 需在设置里重新保存一次开机自启。
2. Double-click `来时路.exe` — no installer, no console window; the **in-app dashboard** opens with your recorded data. / 双击 `来时路.exe`，无安装向导、无控制台窗口，直接打开软件内主界面。
3. On first launch a prompt explains "start automatically with Windows" and asks Yes / No, with **"否" (No) highlighted by default**. Only choosing Yes writes the current-user Run key (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, no admin required). / 首次启动会弹窗询问是否开机自启，默认高亮「否」；选「是」才写入当前用户启动项，无需管理员权限。
4. Change it anytime in the Settings page (bottom "设置" button) or tray right-click → "设置…".

Tray: **left click / double click opens the dashboard**; right-click menu: open dashboard, pause/resume tracking, open annual report, open data folder, settings, exit. Closing the window keeps recording in the tray; **launching `来时路.exe` again does not start a second instance — it brings the existing dashboard to front**. Autostart uses `--background`, so it starts quietly in the tray. / 托盘左键打开主界面；右键菜单可打开主界面、暂停/恢复采集、打开年度报告、打开数据目录、设置、退出；关闭窗口后仍在托盘记录；再次启动不会开第二个实例。

Dashboard (real local `usage.db` plus a few demo games for the games ranking) / 软件内主界面：

<p align="center">
  <img src="assets/dashboard.png" alt="Dashboard" width="760">
</p>

The current dashboard theme uses a warm-paper background, warm-white cards, ink-colored text, coral-orange primary emphasis and teal support accents. The top bar includes a small vector brand mark, and the same palette is used by the settings page and rename dialog.

First-launch autostart prompt ("否" highlighted by default) / 首次启动询问弹窗：

<p align="center">
  <img src="assets/prompt.png" alt="First-run prompt" width="420">
</p>

Settings page (integrated in the same window) / 设置页：

<p align="center">
  <img src="assets/settings.png" alt="Settings" width="760">
</p>

Settings (applies and saves immediately) / 设置项（修改立即生效并保存）：

- **Autostart**: one click toggles the HKCU Run entry; the hint text changes with the state. / 开机自启开关与动态提示。
- **Data location**: shows the current data folder (default `%LOCALAPPDATA%\Laishilu`, or the portable `data` folder next to the exe), with an "open folder" button. / 数据位置显示与打开。
- **Archive location**: shows the archive folder (default `<data>\archive`); can be changed to any folder. / 存档位置显示、打开与更改。
- **Reset data…**: asks for confirmation, shows the full path of the new read-only archive (`usage_reset_<timestamp>.db`), archives current data and restarts from empty; existing reports and settings are kept. / 重置数据并生成新的只读存档。
- **Font size**: Small / Medium / Large (1.12 / 1.24 / 1.36×; default Medium), applied and saved to `config.json` (`ui_font_size`). / 字体大小「小 / 中 / 大」，默认「中」。

Command-line switches of the packaged exe / 打包版命令行开关：

```bat
来时路.exe --install-autostart      :: register autostart for the current exe
来时路.exe --uninstall-autostart    :: remove autostart
来时路.exe --autostart-status       :: show autostart status
来时路.exe --background             :: start quietly in the tray without opening the dashboard
来时路.exe --tick-once              :: collect once + run scheduler once, then exit (debug)
来时路.exe --data-dir D:\LaishiluData  :: use a custom data directory
```

> Windows SmartScreen may warn about an "unknown publisher" on first run because the exe is not code-signed — choose "More info → Run anyway". / 首次运行 SmartScreen 可能提示未知发布者，选「更多信息 → 仍要运行」即可。

### Option 2: run from source / 方式二：从源码运行

Requires Python 3.11+ (standard library only — no `pip install` needed at runtime).

```bat
pythonw run.py                     :: normal start (dashboard + tray, no console)
python run.py --background        :: tray only, no dashboard
python run.py --no-tray           :: foreground debug run, Ctrl+C to exit
python run.py --tick-once         :: collect + schedule once, then exit
python -m laishilu.install        :: register autostart
python -m laishilu.install --status
python -m laishilu.install --uninstall
python tests/acceptance.py        :: run acceptance tests (FR-01 ~ FR-25)
```

## Data directory / 数据目录

Priority: `--data-dir` argument > `LAISHILU_DATA_DIR` env var > **`data` folder next to the exe (portable mode)** > default `%LOCALAPPDATA%\Laishilu\`.

Portable mode: put `来时路.exe` anywhere (e.g. `D:\Laishilu\来时路.exe`) and create a `data` folder next to it; the database, config, backups, archives, reports and logs all live there.

```
usage.db          main database (WAL mode)
config.json       configuration (missing keys fall back to defaults)
games.json        custom game mapping (optional, create it yourself)
archive/          usage_YYYY.db (yearly read-only snapshots), usage_reset_<timestamp>.db
reports/          annual summary HTML reports
backups/          usage-YYYY-MM-DD.db.gz daily backups (14 kept by default)
logs/             laishilu.log rolling log (5 × 1 MB)
```

Typical footprint: roughly 10–30 MB of database per year, around 100 MB of daily backups, one yearly snapshot (cumulative) and < 300 KB per HTML report — about 100–200 MB in the first year. Works fine on an HDD: sessions are kept in memory and merged to disk every 30 s (configurable).

## Collection rules / 采集规则

- Polls the foreground window every 5 s (configurable) and records app name, process name, PID, window title, start/end timestamp, active duration, idle seconds, category and game name.
- **Does not count itself in statistics**: when the dashboard/settings is in the foreground, its own session is recorded under the fixed identity "来时路" and only shown in the bottom-left pill; it never enters the annual report, rankings or any metric.
- **Session identity ignores window titles**: title changes inside the same app do not split a session.
- **Idle**: `GetLastInputInfo` older than 300 s (configurable) goes to `idle_sec` and not to active time; a new session starts when input resumes.
- **Lock / sleep**: lock screen (`OpenInputDesktop` failure) and sleep (abnormal tick gap) produce no active time.
- **Only understandable apps**: shell components (search, start menu, IME, lock screen, taskbar…) are excluded; processes under `C:\Windows\` are ignored except whitelisted tools (Notepad, Calculator, Paint, Terminal, etc.); UWP apps are resolved to real names; File Explorer counts folder windows only.
- **Games**: identified from foreground process via the rules above; every 10 s a background scan records game background run time in `game_runs` (mixed into the app's game-time metric), while active play time comes from `usage_events` and matches `game_runs` foreground time (same endpoints and duration; switching windows / idle / lock / pause / exit all settle the last slice); the annual report and dashboard games ranking display foreground play + background run = total open time (backward compatible with old data).
- **Accuracy**: session end time is the tick that detected the switch/idle/lock, so error ≤ one polling interval (5 s by default). Durations use the monotonic clock: system clock rollbacks, forward jumps and time-sync offset changes neither shrink nor inflate accumulated time, and ongoing sessions / intervals shift onto the new timeline as a whole.

## Annual report & archiving / 年度报告与归档

| When (local time) | Action | File |
|---|---|---|
| Daily | gzip backup of `usage.db`, keep the latest 14 | `backups/usage-YYYY-MM-DD.db.gz` |
| Dec 31 00:00 | preview report (Jan 1 – Dec 30) | `reports/年度总结_2026_截至12-30.html` |
| Jan 1 00:05 | full-year report (including Dec 31) | `reports/年度总结_2026.html` |
| First run of a new year | read-only full-DB snapshot via SQLite backup API | `archive/usage_2026.db` |
| Settings → Reset data… | archive current records as a read-only snapshot and start empty | `<archive folder>/usage_reset_YYYYMMDD-HHMMSS.db` |

- Missed runs (PC off) are generated automatically on the next launch.
- **Existing reports are never overwritten**; manual regeneration writes `..._重生成_YYYYMMDD-HHMMSS.html`.
- The report is a single self-contained HTML file (inline CSS/SVG, no scripts, no external links), viewable offline; only app names are shown by default, not window titles.
- Contents: active time, active days, apps used, game time, idle time, session count, monthly trend, category share, hourly distribution, weekday distribution, top 15 apps, games ranking (foreground play, background run, platform, launch count) and an unrecognized list. Sample: [demo/年度总结_2026_演示.html](demo/年度总结_2026_演示.html).

## Configuration (common `config.json` keys) / 配置

| Key | Default | Meaning |
|---|---|---|
| `poll_interval_sec` | 5 | foreground polling interval |
| `flush_interval_sec` | 30 | flush interval for ongoing sessions / marks / game runs |
| `idle_threshold_sec` | 300 | idle threshold (after this, used time stops and an idle mark starts) |
| `game_scan_enabled` / `game_scan_interval_sec` | true / 10 | background process scan (game runs + background marks) |
| `exclude_processes` | shell components | extra process names to ignore (lowercase) |
| `allowed_system_tools` | Notepad, Calculator, Terminal… | tools under `C:\Windows\` that are counted |
| `extra_exclude_path_contains` | [] | ignore processes whose path contains these substrings |
| `backup_retention` / `backup_gzip` | 14 / true | backups kept / gzip compression |
| `timesync_interval_hours` | 24 | time sync interval |
| `sync_check_interval_sec` | 300 | background check interval for time/catalog sync due status (seconds) |
| `ntp_servers` / `https_time_urls` | Aliyun NTP, Windows NTP, pool; Baidu, Tencent | time sources |
| `catalog_sync_interval_days` | 30 | online catalog sync interval |
| `catalog_url` | "" | public catalog JSON URL (download only) |
| `lookup_url` | "" | endpoint that receives unknown process names and returns identifications (empty = no upload) |
| `log_level` | INFO | log level |

## Custom games (`games.json`)

```json
{
  "MyGame.exe": "My Game",
  "OtherGame.exe": { "name": "Another Game", "platform": "Steam" }
}
```

Keys are process names (case-insensitive); values are a game name or `{name, platform}`. Restart the app after editing.

## Online catalog sync (privacy) / 识别库在线同步（隐私说明）

Every 30 days (`catalog_sync_interval_days`), a background thread checks whether catalog sync is due; network errors or timeouts are skipped silently and logged to `sync_log`, never blocking startup. The wait is interruptible during shutdown:

1. **Download catalog** (`catalog_url`): `GET` returns JSON such as `{"entries": {"mysterytool.exe": {"name": "Mystery Tool", "category": "work"}}}`, merged into `catalog_entries`.
2. **Upload unknown process names** (`lookup_url`, optional): takes unrecognized rows from `usage_events` where `app_name == process_name`, deduplicates and `POST`s `{"client": "Laishilu/0.1", "processes": ["MysteryTool.exe"]}`. The response may use `{"results": {...}}`, `{"entries": {...}}` or a flat dictionary. **Only process names are sent** — no window titles, durations, paths or any usage records.
3. **Backfill**: on success, past rows are updated with the proper app/game name and category.

> Note: `lookup_url` is empty by default (download only, no upload). Most identification actually comes from local sources: exe version info, Steam/Epic local manifests and the built-in list.

## Red lines (enforced by static checks in FR-12) / 红线

- Never uploads window titles, durations or usage records; only sends deduplicated unknown process names to the configured `lookup_url`.
- Never shows save dialogs, never changes the Windows system clock, never asks for admin rights (only writes HKCU Run).
- **Never enables autostart silently**: first launch only asks (default "否").
- Never overwrites existing annual reports or archives.
- If the process name is unavailable, activity still uses the generic label “Unrecognized app”. Window titles remain local database fields and are excluded from the dashboard and reports.
- Runtime uses the Python standard library only — zero third-party runtime dependencies.

## Acceptance tests / 验收

`python tests/acceptance.py` runs FR-01 ~ FR-25, all passing. Tests use injectable fake clocks, fake Win32 backends and temporary data directories, so they do not modify real system settings; tray and dashboard tests create real windows and close them immediately.

| ID | Item | ID | Item |
|---|---|---|---|
| FR-01 | Autostart via HKCU Run, no admin | FR-08 | Yearly read-only archive snapshot |
| FR-02 | Time sync and fallbacks | FR-09 | Year-end generation / catch-up / no overwrite |
| FR-03 | Foreground session saved within 10 s | FR-10 | Report metrics match SQL aggregation |
| FR-04 | Idle / background marks: not used time but open time (idle mark after 5 min, background mark for background processes) | FR-11 | Tray pause / resume / open report / exit |
| FR-05 | Lock screen / sleep not recorded | FR-12 | Static checks of hard constraints |
| FR-06 | Game foreground/background & platform detection | FR-13 | Catalog auto-sync and backfill |
| FR-07 | Daily backup and rotation | FR-14 | First-run autostart prompt (default No) + settings toggle & hint |
| FR-15 | Dashboard data, ranges, buttons (refresh / data folder / settings), foreground-only refresh with immediate refresh when activated, manual refresh, idle / background mark rows, open time, resizable layout, GDI+ vector anti-aliasing, bundled font, self excluded, games ranking, app icons, frame cache redrawing only changed panels; Top 15 rankings and 50 recent entries with dedupe and scrollbar (wheel + draggable thumb), hover tint, right-click rename (card-style dialog: built-in or custom tags, backfilling history, custom tags persisted), soft pre-mixed opaque shadows | FR-16 | Settings page: data location, archive location, reset data with archive path, font size (S/M/L, default M) |
| FR-17 | Time-accounting accuracy and fault tolerance: unified settlement of game foreground slices on idle / switch / lock / pause-resume, `usage_events` and `game_runs` agree, foreground + background = total run time; clock jumps and time-sync offset changes never shrink or inflate accumulated time; idle / lock API failures handled conservatively and logged | | |
| FR-18 | Custom rename is path-scoped: generic process names such as `launcher.exe` / `game.exe` only apply to the exact exe path, so same-named programs in other folders are never misidentified (non-generic names keep global mapping) | | |
| FR-19 | Yearly archives retry one year at a time after failure and never overwrite completed archives | | |
| FR-20 | Cross-day, month and year ranges use interval intersections, game launches are not double-counted, and legacy seconds are preserved | | |
| FR-21 | Game ranking uses foreground play time, while background-only games show 0 seconds of use | | |
| FR-22 | Missing process names use a generic display label, so window titles stay out of the dashboard and annual reports | | |
| FR-23 | Time and catalog sync checks repeat in the background and stop promptly on shutdown | | |
| FR-24 | Failed tray icon registration retries without blocking and cancels its timer on success or exit | | |
| FR-25 | Warm-paper dashboard theme, vector brand mark and palette regression | | |

## Project structure / 目录结构

```
run.py                      entry point (autostart points here when running from source)
build.py                    packaging: PyInstaller onefile exe -> release zip + SHA256
assets/                     icon, dashboard / prompt / settings screenshots
scripts/make_icon.py        generate the icon with Pillow (build time only)
scripts/make_fonts.py       build the bundled Source Han Sans subset (needs fonttools)
scripts/make_shortcut.py    create a Windows .lnk shortcut via Shell COM (ctypes)
laishilu/
  config.py                 defaults, data directory (incl. portable mode), config.json I/O
  schema.sql / db.py        schema, connections, meta helpers
  timesync.py               NTP -> HTTPS -> local clock fallback
  win32.py                  foreground window / idle / lock / process list / exe version (ctypes)
  catalog.py                built-in list + games.json + platform manifests + online sync
  collector.py              foreground session state machine, idle/lock/sleep, process scan (game runs + idle/background marks)
  storage.py                event writes, daily backups, yearly archives, reset archive
  scheduler.py              daily backup, year-end archive, reports, catch-up, no overwrite
  report.py                 SQL aggregation + single-file HTML report
  tray.py                   tray icon and context menu (Win32 via ctypes)
  dashboard_ui.py           dashboard + settings UI: GDI+ vector drawing, ClearType, DPI aware, hover / right-click rename / list scrolling
  rename_ui.py              right-click rename dialog: custom-drawn card style (rounded card, pill tag picker, + new tag, coral primary button, modal)
  taxonomy.py               category tags: built-in colours, custom tags (create / persist / load / merged labels and colours)
  gdiplus.py                minimal GDI+ flat API wrapper (uses system gdiplus.dll)
  fonts.py                  private font loading (Laishilu Sans, SIL OFL 1.1)
  fonts/                    bundled OTF files + OFL.txt
  settings_ui.py            first-run prompt, message/confirm dialogs, folder picker
  app.py                    service wiring and CLI entry
  install.py                autostart registration (HKCU Run)
  seed.py                   demo data generators
tests/acceptance.py         FR-01 ~ FR-25 acceptance tests
demo/                       sample annual report generated from demo data
```

## Build it yourself / 自己打包

```bat
python -m pip install pyinstaller pillow
python build.py     :: produces dist\来时路.exe and release\Laishilu-v0.4.8-win64.zip
```

`build.py` bundles `laishilu/schema.sql` and the fonts into the onefile exe, embeds version resources (product name "来时路", version 0.4.8), and writes `release/SHA256SUMS.txt`.

## License / 许可

Code is released under the [MIT License](LICENSE). The bundled font **Laishilu Sans** is a subset of Source Han Sans (Noto Sans CJK) and is licensed under the [SIL Open Font License 1.1](laishilu/fonts/OFL.txt).
