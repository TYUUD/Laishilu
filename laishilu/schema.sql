-- Laishilu SQLite schema (schema_version = 3)
-- 所有时间戳均为 Unix epoch 秒（UTC），报告展示时转本地时区。

-- 前台会话：一行 = 一次连续的前台使用会话
CREATE TABLE IF NOT EXISTS usage_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    app_name      TEXT    NOT NULL,              -- 展示名：微信 / Google Chrome / Counter-Strike 2
    process_name  TEXT    NOT NULL,              -- 进程名，如 wechat.exe
    pid           INTEGER,
    window_title  TEXT,                          -- 仅本地保存
    exe_path      TEXT,                          -- 通用进程名的实际路径，旧记录留空
    start_ts      INTEGER NOT NULL,              -- 会话开始（epoch 秒）
    end_ts        INTEGER,                       -- 会话结束（epoch 秒）；未结束为 NULL
    duration_sec  INTEGER NOT NULL DEFAULT 0,    -- 活跃秒数（不含空闲）
    idle_sec      INTEGER NOT NULL DEFAULT 0,    -- 会话内被判定为空闲的秒数
    category      TEXT    NOT NULL DEFAULT 'other', -- work/study/browsing/communication/entertainment/game/other
    game_name     TEXT                           -- 游戏名；非游戏为 NULL
);

CREATE INDEX IF NOT EXISTS idx_usage_start   ON usage_events(start_ts);
CREATE INDEX IF NOT EXISTS idx_usage_process ON usage_events(process_name);
CREATE INDEX IF NOT EXISTS idx_usage_game    ON usage_events(game_name);
CREATE INDEX IF NOT EXISTS idx_usage_app     ON usage_events(app_name);

-- 开启标记：一行 = 软件「开着但没在用」的一段连续区间
--   idle       = 挂机：软件在前台，但键鼠长时间无输入（空闲）或锁屏
--   background = 后台：软件进程仍在运行，但当前不是前台在用的软件
-- 这些区间记录「开启时长」，但不计入使用（活跃）时长；只有前台且未空闲的时间才算使用。
CREATE TABLE IF NOT EXISTS usage_marks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    app_name      TEXT    NOT NULL,
    process_name  TEXT    NOT NULL,
    pid           INTEGER,
    exe_path      TEXT,                          -- 通用进程名的实际路径，旧记录留空
    start_ts      INTEGER NOT NULL,              -- 区间开始（epoch 秒）
    end_ts        INTEGER,                       -- 区间结束（epoch 秒；进行中时会随 flush 推进）
    kind          TEXT    NOT NULL DEFAULT 'background', -- idle / background
    category      TEXT    NOT NULL DEFAULT 'other',
    game_name     TEXT                           -- 游戏由 game_runs 单独记录，这里为 NULL
);

CREATE INDEX IF NOT EXISTS idx_marks_start   ON usage_marks(start_ts);
CREATE INDEX IF NOT EXISTS idx_marks_process ON usage_marks(process_name);
CREATE INDEX IF NOT EXISTS idx_marks_app     ON usage_marks(app_name);

-- 后台游戏运行：一行 = 一次游戏进程从启动到退出的运行记录
CREATE TABLE IF NOT EXISTS game_runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    process_name   TEXT    NOT NULL,
    pid            INTEGER,
    game_name      TEXT    NOT NULL,
    platform       TEXT,                         -- Steam / Epic / WeGame / Xbox / GOG / Ubisoft / EA / Battle.net / 独立
    exe_path       TEXT,                         -- 仅本地保存
    start_ts       INTEGER NOT NULL,
    end_ts         INTEGER,
    running_sec    INTEGER NOT NULL DEFAULT 0,   -- 总运行秒数（含后台挂机）
    foreground_sec INTEGER NOT NULL DEFAULT 0    -- 其中位于前台的秒数
);

CREATE INDEX IF NOT EXISTS idx_game_runs_start ON game_runs(start_ts);
CREATE INDEX IF NOT EXISTS idx_game_runs_game  ON game_runs(game_name);

-- 同步日志：校时 / 识别目录同步 / 上传查询
CREATE TABLE IF NOT EXISTS sync_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          INTEGER NOT NULL,                -- 本机时间（epoch 秒）
    kind        TEXT    NOT NULL,                -- time / catalog / lookup / archive
    source      TEXT,                            -- ntp:host / https:url / local / remote / lookup
    ok          INTEGER NOT NULL DEFAULT 0,      -- 1 成功 0 失败
    offset_sec  REAL,                            -- 校时偏移（秒）
    detail      TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_log_ts ON sync_log(ts);

-- 键值元数据：schema_version / clock_offset_sec / clock_source / last_time_sync_ts
-- last_catalog_sync_ts / last_seen_year / archived_year_<y> / last_backup_date / paused ...
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- 识别目录：进程名 -> 软件名/游戏名/分类（来源 builtin/remote/lookup/games_json）
CREATE TABLE IF NOT EXISTS catalog_entries (
    process_name TEXT PRIMARY KEY,               -- 小写进程名，如 wechat.exe
    app_name     TEXT NOT NULL,
    category     TEXT NOT NULL DEFAULT 'other',
    game_name    TEXT,
    platform     TEXT,
    source       TEXT,
    updated_at   INTEGER
);

-- 进程 -> exe 路径（主界面取软件图标用；仅本地保存）
CREATE TABLE IF NOT EXISTS app_paths (
    process_name TEXT PRIMARY KEY,               -- 进程名，如 wechat.exe（与 usage_events.process_name 一致）
    exe_path     TEXT NOT NULL,                  -- exe 完整路径
    updated_at   INTEGER
);
