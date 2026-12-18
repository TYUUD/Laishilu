"""taxonomy：分类（标签）名称、颜色与用户自定义标签。

- 内置分类来自 config.CATEGORIES（key 入库，value 用于展示）
- 用户可在重命名弹窗里新建标签，保存在数据库 meta 的 `custom_categories`
  （JSON 列表：[{"key": "u1", "name": "设计", "color": "#0ea5e9"}]），
  之后重命名其它软件时会和内置标签一起列出。
"""
from __future__ import annotations

import json

from . import db as _db
from .config import CATEGORIES

# 与年度报告 / 主界面共用的内置分类颜色
CATEGORY_COLORS = {
    "work": "#6366f1",
    "study": "#0ea5e9",
    "browsing": "#14b8a6",
    "communication": "#f59e0b",
    "entertainment": "#ec4899",
    "game": "#8b5cf6",
    "other": "#94a3b8",
}
# 自定义标签按创建顺序从这里取颜色
CUSTOM_TAG_PALETTE = [
    "#0ea5e9", "#f97316", "#10b981", "#8b5cf6", "#ef4444",
    "#14b8a6", "#eab308", "#ec4899", "#6366f1", "#06b6d4",
]
CUSTOM_TAGS_META_KEY = "custom_categories"
MAX_TAG_NAME_LEN = 12
DEFAULT_TAG_COLOR = "#94a3b8"


def parse_custom(raw) -> list[dict]:
    """把 meta 里的 JSON 解析为合法的自定义标签列表（容错）。"""
    if not raw:
        return []
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        key = str(it.get("key") or "").strip()
        name = str(it.get("name") or "").strip()[:MAX_TAG_NAME_LEN]
        color = str(it.get("color") or DEFAULT_TAG_COLOR).strip()
        if not key or not name or key in CATEGORIES or key in seen:
            continue
        if not (len(color) == 7 and color.startswith("#")):
            color = DEFAULT_TAG_COLOR
        seen.add(key)
        out.append({"key": key, "name": name, "color": color})
    return out


def load_custom(conn) -> list[dict]:
    """从数据库 meta 读取自定义标签。"""
    try:
        raw = _db.meta_get(conn, CUSTOM_TAGS_META_KEY)
    except Exception:  # noqa: BLE001
        return []
    return parse_custom(raw)


def save_custom(conn, items: list[dict]) -> None:
    _db.meta_set(conn, CUSTOM_TAGS_META_KEY, json.dumps(items, ensure_ascii=False))


def labels(custom: list[dict] | None = None) -> dict[str, str]:
    out = dict(CATEGORIES)
    for c in custom or []:
        out[c["key"]] = c["name"]
    return out


def colors(custom: list[dict] | None = None) -> dict[str, str]:
    out = dict(CATEGORY_COLORS)
    for c in custom or []:
        out[c["key"]] = c["color"]
    return out


def tag_list(custom: list[dict] | None = None) -> list[dict]:
    """重命名弹窗用的标签列表：内置在前（按固定顺序），自定义在后。"""
    out = [{"key": k, "name": v, "color": CATEGORY_COLORS.get(k, DEFAULT_TAG_COLOR), "builtin": True}
           for k, v in CATEGORIES.items()]
    for c in custom or []:
        out.append({"key": c["key"], "name": c["name"], "color": c.get("color") or DEFAULT_TAG_COLOR,
                    "builtin": False})
    return out
