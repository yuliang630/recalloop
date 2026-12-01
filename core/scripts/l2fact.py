#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""L2 事实行：解析、身份、可用性评估（纯函数，无副作用）。

为什么单独成一个模块：
  mem.py 在模块级调用 require_root()，非课程目录 import 会 SystemExit(2)，
  解析与评估逻辑放进 mem.py 就没法直接单测。本模块只 import hashlib / re，
  不读环境变量、不定位工作区、不写盘，任何目录都能 import；
  mem.py 与测试共用同一份实现，避免"两套正则各自漂移"。

注释内语法（向后兼容）：
  <!-- ev: trn_a,trn_b -->            老格式
  <!-- ev: trn_a,trn_b; slot: k -->   新格式，meta 用 ; 分隔
"""

from __future__ import annotations

import hashlib
import re

FACT_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) · (.+?) <!--\s*ev:\s*([^>]*?)-->$")

_META_RE = re.compile(r"^([a-z_]+):\s*(.+)$")


def fact_key(day: str, text: str, evs=()) -> str:
    """事实身份：日期 + 正文 + 证据集合，不落盘、可重算。

    证据一起进哈希：同一天写两条文本相同、证据不同的事实是合法的，
    只用 (day, text) 会让两条撞成同一个 FAC，冲突清单与 --quote 侧车都会串号。
    sorted() 保证证据顺序不影响身份。
    """
    ev = ",".join(sorted(str(e) for e in evs))
    h = hashlib.sha256(f"{day}|{text}|{ev}".encode("utf-8")).hexdigest()[:12]
    return f"FAC-{h}"


def parse_fact(line: str) -> dict | None:
    """把一行 L2 解析成 {day, text, ev, meta, fac}；不匹配返回 None。

    FACT_RE 里的 ``ev:\\s*`` 已被正则消费，group(3) 从第一个 turn_id 开始，
    所以 split(";") 之后不会冒出 meta["ev"]。
    """
    m = FACT_RE.match(str(line).rstrip("\n"))
    if not m:
        return None
    day, text, raw = m.group(1), m.group(2), m.group(3)
    evs: list[str] = []
    meta: dict[str, str] = {}
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        mm = _META_RE.match(part)
        if mm:
            meta[mm.group(1)] = mm.group(2).strip()
        else:
            evs.extend(x.strip() for x in part.split(",") if x.strip())
    return {"day": day, "text": text, "ev": evs, "meta": meta,
            "fac": fact_key(day, text, evs)}


def normalize(text: str) -> str:
    """折叠空白后比较：摘录是多条消息拼的，换行/连续空格差异不该算失配。"""
    return " ".join(str(text or "").split())


def assess(items: list[dict], known, tombstoned=(), quotes=None, excerpts=None,
           rebinds=None, removed=None) -> dict:
    """就地标注可用性并计算冲突；只读，不落盘。

    items 是 parse_fact 的结果外加 line（和 raw）。known 是当前还能读到的
    L1 turn_id 集合；tombstoned 是被墓碑覆盖的 turn_id 集合。
    quotes 是 {fac: quote 记录}（P3 侧车），excerpts 是 {turn_id: excerpt}。
    rebinds 是 {fac: rebind 记录}（重挂证据，后写覆盖先写）；
    removed 是被 fact-remove 移除的 fac 集合。
    """
    known = set(known or ())
    tombs = set(tombstoned or ())
    quotes = quotes or {}
    excerpts = excerpts or {}
    rebinds = rebinds or {}
    removed = set(removed or ())
    for it in items:
        reasons: list[str] = []
        it["removed"] = it["fac"] in removed
        it.pop("rebound_to", None)
        it.pop("rebound_from", None)
        it.pop("quote_stale", None)

        rb = rebinds.get(it["fac"]) or {}
        eff = list(it.get("ev") or [])
        if rb.get("new_ev"):
            it["rebound_from"] = [str(e) for e in (rb.get("old_ev") or eff)]
            it["rebound_to"] = str(rb["new_ev"])
            eff = [it["rebound_to"]]
        it["effective_ev"] = list(eff)

        if it["removed"]:
            it["missing"] = []
            reasons.append("removed")
        elif not eff:
            # 手工编辑删空证据：不可用，但不抛异常
            it["missing"] = []
            reasons.append("evidence_missing")
        else:
            missing = [e for e in eff if e not in known]
            it["missing"] = missing
            if missing:
                if all(e in tombs for e in missing):
                    reasons.append("tombstoned")
                else:
                    reasons.append("evidence_missing")

        if not reasons:
            rec = quotes.get(it["fac"])
            if rec:
                qev = str(rec.get("ev") or (eff[0] if eff else ""))
                if qev not in eff:
                    # rebind 换了证据，旧 quote 挂在不存在的证据上：
                    # 不判 drift，单独标出来让 verify 提示重挂
                    it["quote_stale"] = True
                elif normalize(rec.get("quote")) not in normalize(excerpts.get(qev, "")):
                    reasons.append("quote_drift")
        it["usable"] = not reasons
        it["reasons"] = reasons

    groups: dict[str, list[dict]] = {}
    for it in items:
        slot = (it.get("meta") or {}).get("slot")
        if slot:
            groups.setdefault(slot, []).append(it)
    conflicts = []
    for slot in sorted(groups):
        rows = groups[slot]
        usable = [r for r in rows if r["usable"]]
        texts = {r["text"] for r in usable}
        if len(usable) > 1 and len(texts) > 1:
            conflicts.append({
                "slot": slot,
                "facs": [r["fac"] for r in usable],
                "preview": [r["text"][:60] for r in usable],
                # stale 成员不参与判定，但不能被静默丢掉：
                # "旧结论证据被删 + 新结论写入"否则会表现为"无冲突"
                "excluded_stale": [r["fac"] for r in rows if not r["usable"]],
            })

    removed_n = sum(1 for it in items if it["removed"])
    broken = sum(1 for it in items if not it["usable"] and not it["removed"])
    facs = {it["fac"] for it in items}
    return {
        "total": len(items),
        "usable": len(items) - broken - removed_n,
        "broken": broken,
        "removed": removed_n,
        "items": items,
        "conflicts": conflicts,
        "orphan_quotes": sorted(f for f in quotes if f not in facs),
        "orphan_rebinds": sorted(f for f in rebinds if f not in facs),
        "stale_quotes": sorted(it["fac"] for it in items if it.get("quote_stale")),
        "rebinds": sorted(it["fac"] for it in items if it.get("rebound_to")),
    }
