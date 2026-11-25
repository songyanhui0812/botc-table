"""相克规则检测。

数据来自爬虫产出的 ``data/jinx.json``（百科 `相克规则` 页，131 条）。
相克规则是**规则**而不是角色能力：两名角色同时在场时由说书人宣布，因此这里
只做「检测 + 给出官方原文」，不做效果结算。
"""

from __future__ import annotations

import json
import os


def load_rules(path: str = "data/jinx.json") -> list[dict]:
    if not os.path.exists(path):
        raise FileNotFoundError(f"找不到 {path}，先跑一次爬虫：python -m crawler --out data")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def find_jinx(roles, rules: list[dict] | None = None) -> list[dict]:
    """返回场上角色触发的相克规则。

    只收两个角色都在场的条目；``role_a`` 为空的那些（页面里格式不规整的行）
    不进结果——它们不是成对规则。
    """
    rules = rules if rules is not None else load_rules()
    present = set(roles)
    hits = []
    for rule in rules:
        a, b = rule.get("role_a"), rule.get("role_b")
        if a and b and a in present and b in present:
            hits.append(rule)
    return hits


def by_role(roles, rules: list[dict] | None = None) -> dict[str, list[dict]]:
    """按角色归并：``{角色: [相关相克规则]}``，方便塞进角色卡。"""
    rules = rules if rules is not None else load_rules()
    present = set(roles)
    out: dict[str, list[dict]] = {}
    for rule in find_jinx(roles, rules):
        for side in (rule["role_a"], rule["role_b"]):
            if side in present:
                out.setdefault(side, []).append(rule)
    return out
