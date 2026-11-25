"""夜晚行动顺序。

数据来自 ``data/night_order.json``（百科 `夜晚行动顺序一览`，213 条，分
「首个夜晚 / 其他夜晚」两段）。说书人按表从上到下唤醒角色，所以引擎要做的事
就是：**把全量顺序表按本局在场角色过滤一遍**，保留固定步骤和在场角色。
"""

from __future__ import annotations

import json
import os

#: 表格里页名为「夜晚行动顺序一览」的条目是固定步骤（黄昏、爪牙信息、恶魔信息、黎明……）
FIXED_STEP_PAGE = "夜晚行动顺序一览"

PHASES = ("首个夜晚", "其他夜晚")


def load_book(path: str = "data/night_order.json") -> list[dict]:
    if not os.path.exists(path):
        raise FileNotFoundError(f"找不到 {path}，先跑一次爬虫：python -m crawler --out data")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def sequence(roles, phase: str, book: list[dict] | None = None, *, include_all: bool = False) -> list[dict]:
    """按顺序返回本局要执行的步骤。

    ``include_all=True`` 时返回整张表（教学/查看用），否则只保留固定步骤和在场的角色。
    """
    if phase not in PHASES:
        raise ValueError(f"phase 只能是 {PHASES}，收到 {phase!r}")
    book = book if book is not None else load_book()
    present = set(roles)
    steps = []
    for entry in book:
        if entry.get("phase") != phase:
            continue
        is_fixed = entry.get("page") == FIXED_STEP_PAGE
        if include_all or is_fixed or entry.get("name") in present or entry.get("page") in present:
            steps.append(entry)
    return steps


def first_night(roles, book: list[dict] | None = None) -> list[dict]:
    return sequence(roles, "首个夜晚", book)


def other_nights(roles, book: list[dict] | None = None) -> list[dict]:
    return sequence(roles, "其他夜晚", book)


def who_acts(roles, phase: str, book: list[dict] | None = None) -> list[str]:
    """只关心「今晚谁需要被唤醒」时的简表。"""
    return [
        entry["name"]
        for entry in sequence(roles, phase, book)
        if entry.get("page") != FIXED_STEP_PAGE
    ]
