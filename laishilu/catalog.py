"""识别库 catalog：把「进程名 + exe 路径」翻译成「用户看得懂的软件名 / 游戏名 / 分类 / 平台」。

识别顺序（resolve_game / resolve）：
  1. games.json（用户自定义，最高优先级）
  2. catalog_entries 表（远程目录 / 上传查询结果）
  3. 平台本地清单（Steam appmanifest、Epic manifests）
  4. 内置名单 BUILTIN_GAMES / BUILTIN_APPS
  5. 安装路径启发式（steamapps\\common、WeGameApps 等）
  6. exe 版本信息（FileDescription / ProductName）
  7. 兜底：进程名本身（记为未识别，等待同步回填）

在线同步（每 catalog_sync_interval_days 天一次，默认 30 天）：
  - 下载 catalog_url 指向的公开目录 JSON（GET，不带任何本机数据）
  - 若配置了 lookup_url，把历史未识别进程名去重后 POST 过去（只含 process_name）
  - 同步成功后回填历史 usage_events
  - 任何网络失败都静默跳过并记 sync_log，不抛异常
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
import urllib.request
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from . import db as _db
from . import win32

log = logging.getLogger("laishilu.catalog")

# 当 Win32 前台信息暂时拿不到进程名时，窗口标题仍只作为“有可记录目标”的信号。
# 标题可能包含文档名、聊天内容或网址，绝不能把它写成展示名。
UNKNOWN_APP_NAME = "未识别应用"

# ---------------------------------------------------------------- 内置软件名单
# process_name(小写) -> (app_name, category)
BUILTIN_APPS: dict[str, tuple[str, str]] = {
    # 浏览器
    "chrome.exe": ("Google Chrome", "browsing"),
    "msedge.exe": ("Microsoft Edge", "browsing"),
    "firefox.exe": ("Mozilla Firefox", "browsing"),
    "360se.exe": ("360 安全浏览器", "browsing"),
    "360chrome.exe": ("360 极速浏览器", "browsing"),
    "qqbrowser.exe": ("QQ 浏览器", "browsing"),
    "brave.exe": ("Brave", "browsing"),
    "opera.exe": ("Opera", "browsing"),
    # 通讯
    "wechat.exe": ("微信", "communication"),
    "weixin.exe": ("微信", "communication"),
    "qq.exe": ("QQ", "communication"),
    "tim.exe": ("TIM", "communication"),
    "wxwork.exe": ("企业微信", "communication"),
    "dingtalk.exe": ("钉钉", "communication"),
    "feishu.exe": ("飞书", "communication"),
    "lark.exe": ("飞书", "communication"),
    "telegram.exe": ("Telegram", "communication"),
    "discord.exe": ("Discord", "communication"),
    "ms-teams.exe": ("Microsoft Teams", "communication"),
    "teams.exe": ("Microsoft Teams", "communication"),
    "zoom.exe": ("Zoom", "communication"),
    # 办公 / 开发 / 生产力
    "workbuddy-app.exe": ("WorkBuddy", "work"),
    "workbuddy.exe": ("WorkBuddy", "work"),
    "code.exe": ("Visual Studio Code", "work"),
    "winword.exe": ("Microsoft Word", "work"),
    "excel.exe": ("Microsoft Excel", "work"),
    "powerpnt.exe": ("Microsoft PowerPoint", "work"),
    "outlook.exe": ("Microsoft Outlook", "work"),
    "onenote.exe": ("Microsoft OneNote", "work"),
    "wps.exe": ("WPS Office", "work"),
    "et.exe": ("WPS 表格", "work"),
    "wpp.exe": ("WPS 演示", "work"),
    "wpspdf.exe": ("WPS PDF", "work"),
    "idea64.exe": ("IntelliJ IDEA", "work"),
    "pycharm64.exe": ("PyCharm", "work"),
    "webstorm64.exe": ("WebStorm", "work"),
    "devenv.exe": ("Visual Studio", "work"),
    "notepad++.exe": ("Notepad++", "work"),
    "sublime_text.exe": ("Sublime Text", "work"),
    "windowsterminal.exe": ("Windows Terminal", "work"),
    "wt.exe": ("Windows Terminal", "work"),
    "powershell.exe": ("PowerShell", "work"),
    "pwsh.exe": ("PowerShell", "work"),
    "cmd.exe": ("命令提示符", "work"),
    "postman.exe": ("Postman", "work"),
    "dbeaver.exe": ("DBeaver", "work"),
    "navicat.exe": ("Navicat", "work"),
    "photoshop.exe": ("Adobe Photoshop", "work"),
    "illustrator.exe": ("Adobe Illustrator", "work"),
    "acrobat.exe": ("Adobe Acrobat", "work"),
    "acrord32.exe": ("Adobe Acrobat Reader", "work"),
    # 学习
    "anki.exe": ("Anki", "study"),
    "obsidian.exe": ("Obsidian", "study"),
    "notion.exe": ("Notion", "study"),
    "typora.exe": ("Typora", "study"),
    "zotero.exe": ("Zotero", "study"),
    # 影音娱乐 / 游戏平台
    "cloudmusic.exe": ("网易云音乐", "entertainment"),
    "qqmusic.exe": ("QQ 音乐", "entertainment"),
    "spotify.exe": ("Spotify", "entertainment"),
    "potplayer.exe": ("PotPlayer", "entertainment"),
    "potplayermini.exe": ("PotPlayer", "entertainment"),
    "potplayermini64.exe": ("PotPlayer", "entertainment"),
    "vlc.exe": ("VLC", "entertainment"),
    "bilibili.exe": ("哔哩哔哩", "entertainment"),
    "iqiyi.exe": ("爱奇艺", "entertainment"),
    "obs64.exe": ("OBS Studio", "entertainment"),
    "steam.exe": ("Steam", "entertainment"),
    "epicgameslauncher.exe": ("Epic Games Launcher", "entertainment"),
    "wegame.exe": ("WeGame", "entertainment"),
    "battlenet.exe": ("Battle.net", "entertainment"),
    "riotclientservices.exe": ("Riot Client", "entertainment"),
    # 系统工具（用户主动打开）
    "notepad.exe": ("记事本", "other"),
    "calc.exe": ("计算器", "other"),
    "calculator.exe": ("计算器", "other"),
    "mspaint.exe": ("画图", "other"),
    "taskmgr.exe": ("任务管理器", "other"),
    "control.exe": ("控制面板", "other"),
    "regedit.exe": ("注册表编辑器", "other"),
    "snippingtool.exe": ("截图工具", "other"),
    "screensketch.exe": ("截图工具", "other"),
    "charmap.exe": ("字符映射表", "other"),
    "write.exe": ("写字板", "other"),
    # 其他常见
    "baidunetdisk.exe": ("百度网盘", "other"),
    "aliyundrive.exe": ("阿里云盘", "other"),
    "thunder.exe": ("迅雷", "other"),
    "everything.exe": ("Everything", "other"),
    "bandizip.exe": ("Bandizip", "other"),
    "7zfm.exe": ("7-Zip", "other"),
    "winrar.exe": ("WinRAR", "other"),
    "wechatdevtools.exe": ("微信开发者工具", "work"),
}

# ---------------------------------------------------------------- 内置游戏名单
# process_name(小写) -> (game_name, platform 提示)
BUILTIN_GAMES: dict[str, tuple[str, str]] = {
    "cs2.exe": ("Counter-Strike 2", "Steam"),
    "csgo.exe": ("Counter-Strike: Global Offensive", "Steam"),
    "dota2.exe": ("Dota 2", "Steam"),
    "valorant.exe": ("VALORANT", "Riot"),
    "valorant-win64-shipping.exe": ("VALORANT", "Riot"),
    "league of legends.exe": ("英雄联盟", "WeGame"),
    "tslgame.exe": ("PUBG: BATTLEGROUNDS", "Steam"),
    "pubg.exe": ("PUBG: BATTLEGROUNDS", "Steam"),
    "genshinimpact.exe": ("原神", "独立"),
    "yuanshen.exe": ("原神", "独立"),
    "starrail.exe": ("崩坏：星穹铁道", "独立"),
    "zenlesszonezero.exe": ("绝区零", "独立"),
    "wutheringwaves.exe": ("鸣潮", "独立"),
    "narakabladepoint.exe": ("永劫无间", "Steam"),
    "b1-win64-shipping.exe": ("黑神话：悟空", "Steam"),
    "blackmythwukong.exe": ("黑神话：悟空", "Steam"),
    "gta5.exe": ("Grand Theft Auto V", "Steam"),
    "rdr2.exe": ("Red Dead Redemption 2", "Steam"),
    "cyberpunk2077.exe": ("Cyberpunk 2077", "Steam"),
    "eldenring.exe": ("ELDEN RING", "Steam"),
    "sekiro.exe": ("Sekiro: Shadows Die Twice", "Steam"),
    "darksoulsiii.exe": ("Dark Souls III", "Steam"),
    "mhworld.exe": ("Monster Hunter: World", "Steam"),
    "monsterhunterwilds.exe": ("Monster Hunter Wilds", "Steam"),
    "overwatch.exe": ("Overwatch 2", "Battle.net"),
    "r5apex.exe": ("Apex Legends", "Steam"),
    "destiny2.exe": ("Destiny 2", "Steam"),
    "warframe.x64.exe": ("Warframe", "Steam"),
    "pathofexile.exe": ("Path of Exile", "Steam"),
    "palworld.exe": ("Palworld", "Steam"),
    "valheim.exe": ("Valheim", "Steam"),
    "rust.exe": ("Rust", "Steam"),
    "terraria.exe": ("Terraria", "Steam"),
    "stardew valley.exe": ("Stardew Valley", "Steam"),
    "hollow_knight.exe": ("Hollow Knight", "Steam"),
    "hades.exe": ("Hades", "Steam"),
    "hades2.exe": ("Hades II", "Steam"),
    "bg3.exe": ("Baldur's Gate 3", "Steam"),
    "bg3_dx11.exe": ("Baldur's Gate 3", "Steam"),
    "among us.exe": ("Among Us", "Steam"),
    "left4dead2.exe": ("Left 4 Dead 2", "Steam"),
    "dnf.exe": ("地下城与勇士", "WeGame"),
    "crossfire.exe": ("穿越火线", "WeGame"),
    "nz.exe": ("逆战", "WeGame"),
    "minecraft.windows.exe": ("Minecraft", "Xbox"),
}

# 路径标记 -> 平台（顺序敏感：长的、具体的在前）
_PATH_RULES: list[tuple[str, str]] = [
    ("\\steamapps\\common\\", "Steam"),
    ("\\wegameapps\\", "WeGame"),
    ("\\ubisoft game launcher\\games\\", "Ubisoft"),
    ("\\gog games\\", "GOG"),
    ("\\ea games\\", "EA"),
    ("\\origin games\\", "EA"),
    ("\\xboxgames\\", "Xbox"),
]

# 启动器/平台进程：属于软件，不算游戏
LAUNCHER_PROCESSES = {
    "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "wegame.exe",
    "battlenet.exe", "riotclientservices.exe", "riotclientux.exe", "galaxylauncher.exe",
    "upc.exe", "eadesktop.exe", "origin.exe",
}

# 通用进程名：大量互不相关的软件/游戏都会用（如米哈游启动器、各类游戏启动器都叫 launcher.exe）。
# 用户自定义重命名时不能按进程名全局生效，必须限定到具体 exe 路径，否则同名进程互相误伤。
GENERIC_PROCESS_NAMES = {
    "launcher.exe", "game.exe", "start.exe", "play.exe", "boot.exe",
    "main.exe", "app.exe", "client.exe", "run.exe",
    "setup.exe", "uninstall.exe", "update.exe", "helper.exe", "service.exe",
    "electron.exe", "crashhandler.exe", "crashreport.exe", "unins000.exe",
}


def is_generic_process(process_name: str) -> bool:
    return str(process_name or "").strip().lower() in GENERIC_PROCESS_NAMES


def _norm_exe(exe_path: str) -> str:
    return str(exe_path or "").replace("/", chr(92)).strip().lower()


@dataclass
class Resolved:
    app_name: str
    category: str = "other"
    game_name: str | None = None
    platform: str | None = None
    track: bool = True


def platform_from_path(path: str) -> tuple[str, str] | None:
    """从 exe 路径判断 (平台, 游戏目录名猜测)；不是游戏安装目录返回 None。"""
    raw = (path or "").replace("/", chr(92))
    low = raw.lower()
    if not low:
        return None
    for marker, plat in _PATH_RULES:
        i = low.find(marker)
        if i >= 0:
            rest = raw[i + len(marker):]
            seg = rest.split(chr(92), 1)[0].strip()
            if seg and not seg.lower().endswith(".exe"):
                return plat, seg
    if chr(92) + "epic games" + chr(92) in low and chr(92) + "launcher" + chr(92) not in low and "epicgameslauncher" not in low:
        marker = chr(92) + "epic games" + chr(92)
        i = low.find(marker)
        rest = raw[i + len(marker):]
        seg = rest.split(chr(92), 1)[0].strip()
        if seg and seg.lower() != "launcher" and not seg.lower().endswith(".exe"):
            return "Epic", seg
    return None


# ---------------------------------------------------------------- HTTP（可被测试替换）
def http_get_json(url: str, timeout: float = 10.0):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Laishilu/0.1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_post_json(url: str, payload: dict, timeout: float = 10.0):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"User-Agent": "Laishilu/0.1", "Content-Type": "application/json",
                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _normalize_entry(val) -> dict | None:
    """把目录里的值统一成 {app_name, category, game_name, platform}。"""
    if isinstance(val, str):
        name = val.strip()
        return {"app_name": name, "category": "other", "game_name": None, "platform": None} if name else None
    if isinstance(val, dict):
        game = val.get("game_name") or val.get("game")
        if isinstance(game, bool):
            game = None
        name = val.get("app_name") or val.get("name") or val.get("display_name") or game
        if not name:
            return None
        name = str(name).strip()
        game_name = str(game).strip() if game else None
        category = str(val.get("category") or ("game" if game_name else "other")).strip() or "other"
        platform = val.get("platform")
        return {
            "app_name": name,
            "category": category,
            "game_name": game_name,
            "platform": str(platform).strip() if platform else None,
        }
    return None


def _extract_mapping(data) -> dict:
    """从远程响应里提取 {process_name: entry}。兼容 {"results": {...}} / {"entries": {...}} / 扁平字典 / 列表。"""
    if isinstance(data, dict):
        for key in ("results", "entries", "processes"):
            if isinstance(data.get(key), dict):
                return data[key]
        return {k: v for k, v in data.items() if isinstance(v, (str, dict)) and k not in ("client", "ok", "error")}
    if isinstance(data, list):
        out = {}
        for item in data:
            if isinstance(item, dict) and item.get("process_name"):
                out[str(item["process_name"])] = item
        return out
    return {}


class Catalog:
    def __init__(self, config=None, db_path: str | os.PathLike | None = None,
                 entries: dict | None = None, scan_platforms: bool = True, storage=None):
        self.config = config
        self.db_path = Path(db_path) if db_path else None
        # 可选的共享 Storage。在线回填时用它串行化写入并通知界面刷新。
        self.storage = storage
        self.exclude = {p.lower() for p in (config.get("exclude_processes") if config else [])}
        self.allowed_sys = {p.lower() for p in (config.get("allowed_system_tools") if config else [])}
        self.sys_prefixes = [p.lower() for p in (
            config.get("system_path_prefixes") if config else ["c:\\windows\\"])]
        self.extra_exclude_contains = [p.lower() for p in (
            config.get("extra_exclude_path_contains") if config else [])]
        self.track_explorer = bool(config.get("track_explorer_windows", True)) if config else True
        self.explorer_name = config.get("explorer_app_name", "文件资源管理器") if config else "文件资源管理器"
        self.timeout = float(config.get("catalog_timeout_sec", 10)) if config else 10.0
        self.games: dict[str, tuple[str, str | None]] = {}
        self.entries: dict[str, dict] = {}
        self.path_entries: dict[str, dict] = {}   # 归一化 exe 路径 -> 用户自定义条目（通用进程名专用）
        self.platform_dirs: list[tuple[str, str, str]] = []
        self._ver_cache: dict[str, str] = {}

        if config is not None:
            self.load_games_file(config.games_path)
        if entries:
            self._merge_entries(entries, source="init", persist=False)
        if self.db_path and self.db_path.exists():
            self.load_entries_from_db()
        if scan_platforms:
            try:
                self.refresh_platforms()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ 加载
    def load_games_file(self, path: str | os.PathLike | None) -> int:
        """games.json：{"mygame.exe": "My Game"} 或 {"mygame.exe": {"name": "...", "platform": "Steam"}}"""
        self.games = {}
        if not path:
            return 0
        p = Path(path)
        if not p.exists():
            return 0
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        if isinstance(data, dict):
            for key, val in data.items():
                proc = str(key).strip().lower()
                if not proc:
                    continue
                if isinstance(val, str) and val.strip():
                    self.games[proc] = (val.strip(), None)
                elif isinstance(val, dict):
                    name = val.get("name") or val.get("app_name") or val.get("game_name")
                    if name:
                        self.games[proc] = (str(name).strip(), val.get("platform") or None)
        return len(self.games)

    def load_entries_from_db(self) -> int:
        if not self.db_path or not self.db_path.exists():
            return 0
        conn = None
        try:
            conn = _db.connect(self.db_path)
            for row in conn.execute("SELECT process_name, app_name, category, game_name, platform, source FROM catalog_entries"):
                if row["source"] in ("remote", "lookup") and is_generic_process(row["process_name"]):
                    continue
                self.entries[row["process_name"]] = {
                    "app_name": row["app_name"], "category": row["category"] or "other",
                    "game_name": row["game_name"], "platform": row["platform"], "source": row["source"],
                }
        except Exception:  # noqa: BLE001
            pass
        finally:
            if conn is not None:
                conn.close()
        self._load_path_entries()
        return len(self.entries)

    def _load_path_entries(self) -> None:
        """从 meta.user_path_rules 读取按 exe 路径限定的用户自定义条目。"""
        self.path_entries = {}
        if not self.db_path or not self.db_path.exists():
            return
        conn = None
        try:
            conn = _db.connect(self.db_path)
            raw = _db.meta_get(conn, "user_path_rules")
            if not raw:
                return
            data = json.loads(raw)
            if not isinstance(data, dict):
                return
            for key, val in data.items():
                norm = _normalize_entry(val) if isinstance(val, dict) else None
                if norm and str(key).strip():
                    self.path_entries[_norm_exe(key)] = norm
        except Exception:  # noqa: BLE001
            pass
        finally:
            if conn is not None:
                conn.close()

    def _save_path_entries(self, proc: str, entries: dict) -> bool:
        """路径规则和旧全局规则在同一事务中切换，提交成功后才更新内存。"""
        if not self.db_path or not self.db_path.exists():
            return False
        conn = None
        try:
            conn = _db.connect(self.db_path)
            with conn:
                _db.meta_set(conn, "user_path_rules", json.dumps(entries, ensure_ascii=False))
                conn.execute(
                    "DELETE FROM catalog_entries WHERE lower(process_name) = ? AND source = 'user'",
                    (proc,))
            return True
        except Exception:  # noqa: BLE001
            log.exception("save path-scoped catalog rules failed")
            return False
        finally:
            if conn is not None:
                conn.close()

    def _path_entry(self, exe_path: str) -> dict | None:
        key = _norm_exe(exe_path)
        if not key:
            return None
        return self.path_entries.get(key)

    def _merge_entries(self, mapping: dict, source: str | None = None, persist: bool = True,
                       conn: sqlite3.Connection | None = None) -> int:
        """合并 {process: entry} 到内存和 catalog_entries 表，返回合并条数。"""
        own_conn = False
        if persist and conn is None and self.db_path and self.db_path.exists():
            conn = _db.connect(self.db_path)
            own_conn = True
        now = int(time.time())
        n = 0
        try:
            for key, val in (mapping or {}).items():
                proc = str(key).strip().lower()
                if not proc:
                    continue
                # 远程目录 / lookup 只提供辅助识别，不能覆盖用户明确保存的名称。
                existing = self.entries.get(proc)
                if source in ("remote", "lookup"):
                    if is_generic_process(proc):
                        # 通用进程名没有唯一路径，拒绝写入全局规则，避免重新引入
                        # launcher.exe / game.exe 同名程序互相误认。
                        continue
                    if existing and existing.get("source") == "user":
                        continue
                    if conn is not None and (not existing or existing.get("source") != "user"):
                        row = conn.execute(
                            "SELECT source FROM catalog_entries WHERE lower(process_name) = ?",
                            (proc,)).fetchone()
                        if row and row[0] == "user":
                            continue
                norm = _normalize_entry(val)
                if not norm:
                    continue
                norm["source"] = source
                self.entries[proc] = norm
                n += 1
                if persist and conn is not None:
                    conn.execute(
                        "INSERT INTO catalog_entries(process_name, app_name, category, game_name, platform, source, updated_at) "
                        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(process_name) DO UPDATE SET "
                        "app_name=excluded.app_name, category=excluded.category, game_name=excluded.game_name, "
                        "platform=excluded.platform, source=excluded.source, updated_at=excluded.updated_at",
                        (proc, norm["app_name"], norm["category"], norm["game_name"], norm["platform"], source, now))
            if persist and conn is not None and own_conn:
                conn.commit()
        finally:
            if own_conn and conn is not None:
                conn.close()
        return n

    # ------------------------------------------------------------ 平台本地清单
    def refresh_platforms(self) -> int:
        """扫描 Steam / Epic 本地清单，建立「安装目录 -> 游戏名」映射。"""
        found: dict[str, tuple[str, str]] = {}
        for prefix, name, plat in self._scan_steam():
            found[prefix] = (name, plat)
        for prefix, name, plat in self._scan_epic():
            found[prefix] = (name, plat)
        self.platform_dirs = sorted(
            ((p, n, pl) for p, (n, pl) in found.items()), key=lambda x: -len(x[0]))
        return len(self.platform_dirs)

    @staticmethod
    def _scan_steam() -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        candidates: list[Path] = []
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam_path, _ = winreg.QueryValueEx(key, "SteamPath")
                if steam_path:
                    candidates.append(Path(steam_path))
        except Exception:  # noqa: BLE001
            pass
        for p in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam", r"D:\Steam", r"D:\SteamLibrary"):
            candidates.append(Path(p))
        libs: list[Path] = []
        for c in candidates:
            if not c.exists():
                continue
            libs.append(c)
            vdf = c / "steamapps" / "libraryfolders.vdf"
            if vdf.exists():
                try:
                    text = vdf.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                        libs.append(Path(m.group(1).replace("\\\\", "\\")))
                except Exception:  # noqa: BLE001
                    pass
        seen: set[str] = set()
        for lib in libs:
            sa = lib / "steamapps"
            if not sa.exists():
                continue
            try:
                manifests = list(sa.glob("appmanifest_*.acf"))
            except OSError:
                continue
            for acf in manifests:
                try:
                    text = acf.read_text(encoding="utf-8", errors="ignore")
                    nm = re.search(r'"name"\s+"([^"]+)"', text)
                    inst = re.search(r'"installdir"\s+"([^"]+)"', text)
                    if not (nm and inst):
                        continue
                    prefix = str(sa / "common" / inst.group(1)).lower().rstrip("\\") + "\\"
                    if prefix in seen:
                        continue
                    seen.add(prefix)
                    out.append((prefix, nm.group(1), "Steam"))
                except Exception:  # noqa: BLE001
                    continue
        return out

    @staticmethod
    def _scan_epic() -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        manifest_dir = Path(program_data) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        if not manifest_dir.exists():
            return out
        for item in manifest_dir.glob("*.item"):
            try:
                data = json.loads(item.read_text(encoding="utf-8", errors="ignore"))
                name = data.get("DisplayName")
                loc = data.get("InstallLocation")
                if not (name and loc):
                    continue
                prefix = str(Path(loc)).lower().rstrip("\\") + "\\"
                out.append((prefix, str(name), "Epic"))
            except Exception:  # noqa: BLE001
                continue
        return out

    # ------------------------------------------------------------ 识别
    def _display_from_version(self, exe_path: str) -> str:
        low = (exe_path or "").lower()
        if not low:
            return ""
        if low in self._ver_cache:
            return self._ver_cache[low]
        desc = ""
        try:
            info = win32.get_file_version_strings(exe_path)
            desc = (info.get("FileDescription") or info.get("ProductName") or "").strip()
        except Exception:  # noqa: BLE001
            desc = ""
        if desc.lower() in ("applicationframehost", "application frame host"):
            desc = ""
        desc = desc[:80]
        self._ver_cache[low] = desc
        return desc

    def resolve_game(self, process_name: str, exe_path: str = "") -> tuple[str, str | None] | None:
        """若进程是游戏，返回 (游戏名, 平台)；否则 None。"""
        p = (process_name or "").lower()
        low = (exe_path or "").replace("/", chr(92)).lower()
        pe = self._path_entry(exe_path)
        if pe:
            # 明确按路径标成软件时，规则必须阻断后面的游戏名单 / 安装目录启发式，
            # 否则同一 exe 既可能被用户标成软件又被路径重新识别成游戏。
            if pe.get("game_name"):
                return pe["game_name"], pe.get("platform")
            return None
        if p in LAUNCHER_PROCESSES:
            return None
        if p in self.games:
            name, plat = self.games[p]
            if not plat:
                hit = platform_from_path(low)
                plat = hit[0] if hit else None
            return name, plat
        e = self.entries.get(p)
        if e and e.get("game_name"):
            plat = e.get("platform")
            if not plat:
                hit = platform_from_path(low)
                plat = hit[0] if hit else None
            return e["game_name"], plat
        if low:
            for prefix, name, plat in self.platform_dirs:
                if low.startswith(prefix):
                    return name, plat
        if p in BUILTIN_GAMES:
            name, hint = BUILTIN_GAMES[p]
            hit = platform_from_path(low)
            return name, (hit[0] if hit else hint)
        if low:
            hit = platform_from_path(low)
            if hit:
                return hit[1], hit[0]
        return None

    def resolve(self, process_name: str, exe_path: str = "", window_title: str = "",
                class_name: str = "", pid: int = 0) -> Resolved:
        """把前台进程解析成可统计的条目（或标记 track=False 表示不统计）。"""
        p = (process_name or "").lower()
        if not p:
            if window_title and window_title.strip():
                # 只使用标题判断“值得记录”，展示名固定为通用标签，避免文档名、网址、
                # 聊天内容等窗口标题进入主界面、报告或后续识别流程。
                return Resolved(app_name=UNKNOWN_APP_NAME, category="other", track=True)
            return Resolved(app_name="", track=False)
        low_path = (exe_path or "").replace("/", chr(92)).lower()

        # 文件资源管理器：只算文件夹窗口，不算桌面/任务栏
        if p == "explorer.exe":
            if (self.track_explorer and class_name in ("CabinetWClass", "ExploreWClass")
                    and window_title.strip() and window_title.strip() != "Program Manager"):
                return Resolved(app_name=self.explorer_name, category="other", track=True)
            return Resolved(app_name=self.explorer_name, track=False)

        if p in self.exclude:
            return Resolved(app_name=p, track=False)
        if any(x and x in low_path for x in self.extra_exclude_contains):
            return Resolved(app_name=p, track=False)

        pe = self._path_entry(exe_path)
        if pe:
            return Resolved(app_name=pe["app_name"], category=pe.get("category") or "other",
                            game_name=pe.get("game_name"), platform=pe.get("platform"), track=True)

        g = self.resolve_game(p, exe_path)
        if g:
            return Resolved(app_name=g[0], category="game", game_name=g[0], platform=g[1], track=True)

        e = self.entries.get(p)
        if e:
            return Resolved(app_name=e["app_name"], category=e.get("category") or "other",
                            platform=e.get("platform"), track=True)

        if p in BUILTIN_APPS:
            name, cat = BUILTIN_APPS[p]
            return Resolved(app_name=name, category=cat, track=True)

        if p in self.allowed_sys:
            return Resolved(app_name=self._display_from_version(exe_path) or p, category="other", track=True)

        if low_path and any(low_path.startswith(pref) for pref in self.sys_prefixes):
            return Resolved(app_name=p, track=False)

        desc = self._display_from_version(exe_path)
        return Resolved(app_name=desc or p, category="other", track=True)

    # ------------------------------------------------------------ 用户自定义识别（右键重命名）
    def set_custom_entry(self, process_name: str, name: str, is_game: bool,
                         category: str = "other", platform: str | None = None,
                         exe_path: str = "") -> int:
        """把用户重命名的进程写入识别名单（内存 + catalog_entries 表，source='user'）。

        is_game=True 时作为游戏识别（resolve_game 返回新游戏名），否则作为软件显示新名字。
        立即对后续采集生效；历史记录由 Storage.reclassify_process 回填。

        通用进程名（launcher.exe / game.exe 等，很多不相关的程序同名）不写全局进程名映射，
        只按 exe 完整路径生效（存 meta.user_path_rules）；未提供 exe_path 时拒绝写入，
        避免把同名进程一并误认。写入路径规则时会清掉该进程名遗留的全局自定义条目。
        """
        proc = str(process_name or "").strip().lower()
        title = str(name or "").strip()
        if not proc or not title:
            return 0
        cat = "game" if is_game else (category or "other")
        if not is_game and cat == "game":
            cat = "other"
        entry = {
            "app_name": title, "category": cat,
            "game_name": title if is_game else None,
            "platform": (platform or ("独立" if is_game else None)),
        }
        if is_generic_process(proc):
            key = _norm_exe(exe_path)
            if not key:
                return 0
            entries = {**self.path_entries, key: entry}
            if not self._save_path_entries(proc, entries):
                return 0
            self.path_entries = entries
            if self.entries.get(proc, {}).get("source") == "user":
                self.entries.pop(proc)
            return 1
        return self._merge_entries({proc: entry}, source="user", persist=True)

    # ------------------------------------------------------------ 在线同步
    def unknown_processes(self, conn: sqlite3.Connection) -> list[str]:
        rows = conn.execute(
            "SELECT DISTINCT process_name FROM usage_events "
            "WHERE process_name != '' AND lower(app_name) = lower(process_name) "
            "ORDER BY process_name").fetchall()
        return [r[0] for r in rows]

    def backfill_history(self, conn: sqlite3.Connection, *, commit: bool = True,
                         bump: bool = True) -> int:
        """用当前识别库回填历史上 app_name 仍是进程名兜底的记录，返回更新行数。"""
        lock = getattr(self.storage, "_lock", None)
        with (lock if lock is not None else nullcontext()):
            updated = 0
            for proc in self.unknown_processes(conn):
                if is_generic_process(proc):
                    continue
                r = self.resolve(proc, "", "", "", 0)
                if r.track and r.app_name and r.app_name.lower() != proc.lower():
                    args = (r.app_name, r.category, r.game_name, proc.lower())
                    for table in ("usage_events", "usage_marks"):
                        cur = conn.execute(
                            f"UPDATE {table} SET app_name = ?, category = ?, game_name = ? "
                            "WHERE lower(process_name) = ? AND lower(app_name) = lower(process_name)",
                            args)
                        updated += cur.rowcount or 0
            if commit:
                conn.commit()
            if bump and updated and hasattr(self.storage, "_bump"):
                self.storage._bump()
        return updated

    def sync(self, now: int | None = None, force: bool = False) -> dict | None:
        """到期（默认 30 天）执行一次在线同步；未到期返回 None。永不抛网络异常。"""
        if not self.db_path or not self.db_path.exists():
            return None
        now = int(now if now is not None else time.time())
        interval = float(self.config.get("catalog_sync_interval_days", 30) if self.config else 30) * 86400.0
        lock = getattr(self.storage, "_lock", None)

        def read_sync_state() -> tuple[object, list[str]]:
            """Read the due marker and upload candidates without holding a network call."""
            with (lock if lock is not None else nullcontext()):
                if self.storage is not None and getattr(self.storage, "conn", None) is not None:
                    conn = self.storage.conn
                    return (_db.meta_get(conn, "last_catalog_sync_ts"), self.unknown_processes(conn))
                conn = _db.connect(self.db_path)
                try:
                    return (_db.meta_get(conn, "last_catalog_sync_ts"), self.unknown_processes(conn))
                finally:
                    conn.close()

        last, unknown = read_sync_state()
        if not force and last is not None and (now - int(float(last))) < interval:
            return None

        # 网络请求必须在共享存储锁外完成，避免阻塞采集和界面读写。
        summary = {"downloaded": 0, "uploaded": 0, "resolved": 0, "ok": True, "detail": ""}
        errors: list[str] = []
        url = (self.config.get("catalog_url") or "").strip() if self.config else ""
        lookup = (self.config.get("lookup_url") or "").strip() if self.config else ""
        remote_mapping: dict = {}
        lookup_mapping: dict = {}

        if url:
            try:
                remote_mapping = _extract_mapping(http_get_json(url, timeout=self.timeout))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"download:{type(exc).__name__}")
                summary["ok"] = False
        if lookup and unknown:
            try:
                payload = {"client": "Laishilu/0.1", "processes": unknown}
                lookup_mapping = _extract_mapping(http_post_json(lookup, payload, timeout=self.timeout))
                summary["uploaded"] = len(unknown)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"lookup:{type(exc).__name__}")
                summary["ok"] = False

        own_conn = False
        with (lock if lock is not None else nullcontext()):
            if self.storage is not None and getattr(self.storage, "conn", None) is not None:
                conn = self.storage.conn
            else:
                conn = _db.connect(self.db_path)
                own_conn = True
            try:
                # Another worker may have completed a sync while this one was online.
                current_last = _db.meta_get(conn, "last_catalog_sync_ts")
                if (not force and current_last is not None
                        and (now - int(float(current_last))) < interval):
                    return None

                if remote_mapping:
                    summary["downloaded"] = self._merge_entries(
                        remote_mapping, source="remote", persist=True, conn=conn)
                if lookup_mapping:
                    summary["resolved"] = self._merge_entries(
                        lookup_mapping, source="lookup", persist=True, conn=conn)

                # 回填、提交和写版本通知均在同一共享锁内完成。
                backfilled = self.backfill_history(conn, commit=False, bump=False)
                summary["resolved"] += backfilled
                src = "remote" if url else ("lookup" if lookup else "none")
                detail = (f"downloaded={summary['downloaded']} uploaded={summary['uploaded']} "
                          f"resolved={summary['resolved']}")
                if errors:
                    detail += "; " + "; ".join(errors)
                _db.meta_set(conn, "last_catalog_sync_ts", str(now))
                conn.execute(
                    "INSERT INTO sync_log(ts, kind, source, ok, offset_sec, detail) VALUES(?,?,?,?,?,?)",
                    (now, "catalog", src, 1 if summary["ok"] else 0, None, detail[:500]))
                conn.commit()
                if backfilled and hasattr(self.storage, "_bump"):
                    self.storage._bump()
                summary["detail"] = detail
            finally:
                if own_conn:
                    conn.close()

        try:
            self.refresh_platforms()
        except Exception:  # noqa: BLE001
            pass
        return summary
