# -*- coding: utf-8 -*-
"""P0：L2 事实的解析、身份与失效降级（A-系列评审后的版本）。

分两层：
  1. 纯函数层直接 import l2fact（它不该有副作用，任何目录都能 import）；
  2. 命令层走 subprocess（mem.py 模块级 require_root()，不能 import）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PACK = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
MEMPY = os.path.join(PACK, "core", "scripts", "mem.py")
sys.path.insert(0, os.path.join(PACK, "core", "scripts"))
sys.path.insert(0, os.path.join(PACK, "tests", "fixtures"))

import build as fixtures  # noqa: E402
import l2fact  # noqa: E402

ENV = {k: v for k, v in os.environ.items()
       if k not in ("MEMORY_ROOT", "RECALLOOP_COURSE", "STUDYLOOP_COURSE",
                    "RECALLOOP_SCOPE")}
ENV["PYTHONIOENCODING"] = "utf-8"


def run(args, cwd):
    return subprocess.run([sys.executable, MEMPY] + args, cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=ENV)


def note(root, text):
    proc = run(["note", "--text", text], root)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    return re.search(r"(trn_\d{8}_[0-9a-f]+)", proc.stdout).group(1)


def make(day, text, evs, slot=None, line=1):
    return {"day": day, "text": text, "ev": list(evs),
            "meta": {"slot": slot} if slot else {},
            "fac": l2fact.fact_key(day, text, evs), "line": line}


class ParseFact(unittest.TestCase):
    def test_old_format(self):
        fact = l2fact.parse_fact("- 2026-11-30 · 甲 <!-- ev: trn_a,trn_b -->")
        self.assertEqual(["trn_a", "trn_b"], fact["ev"])
        self.assertEqual({}, fact["meta"])
        self.assertEqual("甲", fact["text"])
        self.assertEqual("2026-11-30", fact["day"])

    def test_new_format_with_slot(self):
        fact = l2fact.parse_fact("- 2026-11-30 · 乙 <!-- ev: trn_c; slot: k1 -->")
        self.assertEqual(["trn_c"], fact["ev"])
        self.assertEqual({"slot": "k1"}, fact["meta"])

    def test_multiple_evidence(self):
        fact = l2fact.parse_fact("- 2026-12-01 · 丙 <!-- ev: trn_a, trn_b,trn_c; slot: x.y -->")
        self.assertEqual(["trn_a", "trn_b", "trn_c"], fact["ev"])
        self.assertEqual("x.y", fact["meta"]["slot"])

    def test_non_fact_lines(self):
        for line in ("# L2 事实 · scope=default", "", "正文段落",
                     "- 2026-11-30 少了分隔点 <!-- ev: trn_a -->",
                     "- 2026-11-30 · 甲 <!-- 没有 ev -->"):
            self.assertIsNone(l2fact.parse_fact(line), line)

    def test_trailing_newline_tolerated(self):
        self.assertIsNotNone(l2fact.parse_fact("- 2026-11-30 · 甲 <!-- ev: trn_a -->\n"))


class FactKey(unittest.TestCase):
    def test_stable(self):
        self.assertEqual(l2fact.fact_key("2026-11-30", "甲", ["trn_a"]),
                         l2fact.fact_key("2026-11-30", "甲", ["trn_a"]))

    def test_text_change_changes_key(self):
        self.assertNotEqual(l2fact.fact_key("2026-11-30", "甲"),
                            l2fact.fact_key("2026-11-30", "乙"))

    def test_evidence_participates(self):
        self.assertNotEqual(l2fact.fact_key("2026-11-30", "甲", ["trn_a"]),
                            l2fact.fact_key("2026-11-30", "甲", ["trn_b"]))

    def test_evidence_order_irrelevant(self):
        self.assertEqual(l2fact.fact_key("2026-11-30", "甲", ["trn_a", "trn_b"]),
                         l2fact.fact_key("2026-11-30", "甲", ["trn_b", "trn_a"]))


class Assess(unittest.TestCase):
    def test_all_evidence_present(self):
        res = l2fact.assess([make("2026-11-30", "甲", ["trn_a"])], {"trn_a"})
        it = res["items"][0]
        self.assertTrue(it["usable"])
        self.assertEqual([], it["reasons"])
        self.assertEqual(1, res["usable"])
        self.assertEqual(0, res["broken"])

    def test_missing_evidence(self):
        res = l2fact.assess([make("2026-11-30", "甲", ["trn_a"])], set())
        it = res["items"][0]
        self.assertFalse(it["usable"])
        self.assertEqual(["evidence_missing"], it["reasons"])
        self.assertEqual(["trn_a"], it["missing"])

    def test_partial_missing_is_unusable(self):
        res = l2fact.assess([make("2026-11-30", "甲", ["trn_a", "trn_b"])], {"trn_a"})
        self.assertFalse(res["items"][0]["usable"])
        self.assertEqual(["trn_b"], res["items"][0]["missing"])

    def test_tombstoned(self):
        res = l2fact.assess([make("2026-11-30", "甲", ["trn_a"])], set(), {"trn_a"})
        self.assertEqual(["tombstoned"], res["items"][0]["reasons"])

    def test_mixed_missing_stays_evidence_missing(self):
        res = l2fact.assess([make("2026-11-30", "甲", ["trn_a", "trn_b"])],
                            set(), {"trn_a"})
        self.assertEqual(["evidence_missing"], res["items"][0]["reasons"])

    def test_empty_evidence_is_stale_not_crash(self):
        res = l2fact.assess([make("2026-11-30", "甲", [])], set())
        it = res["items"][0]
        self.assertFalse(it["usable"])
        self.assertEqual(["evidence_missing"], it["reasons"])
        self.assertEqual([], it["missing"])

    def test_conflict_same_slot_different_text(self):
        items = [make("2026-11-30", "甲", ["trn_a"], "controlnet.prompt"),
                 make("2026-11-30", "乙", ["trn_b"], "controlnet.prompt")]
        res = l2fact.assess(items, {"trn_a", "trn_b"})
        self.assertEqual(1, len(res["conflicts"]))
        self.assertEqual("controlnet.prompt", res["conflicts"][0]["slot"])
        self.assertEqual(2, len(res["conflicts"][0]["facs"]))

    def test_same_slot_same_text_not_conflict(self):
        items = [make("2026-11-30", "甲", ["trn_a"], "k"),
                 make("2026-12-01", "甲", ["trn_b"], "k")]
        res = l2fact.assess(items, {"trn_a", "trn_b"})
        self.assertEqual([], res["conflicts"])

    def test_no_slot_no_conflict(self):
        items = [make("2026-11-30", "甲", ["trn_a"]), make("2026-11-30", "乙", ["trn_b"])]
        self.assertEqual([], l2fact.assess(items, {"trn_a", "trn_b"})["conflicts"])

    def test_conflict_reports_excluded_stale(self):
        items = [make("2026-11-30", "甲", ["trn_a"], "k", 1),
                 make("2026-11-30", "乙", ["trn_b"], "k", 2),
                 make("2026-11-30", "丙", ["trn_gone"], "k", 3)]
        res = l2fact.assess(items, {"trn_a", "trn_b"})
        self.assertEqual(2, len(res["conflicts"][0]["facs"]))
        self.assertEqual(1, len(res["conflicts"][0]["excluded_stale"]))


class SlotAndQuote(unittest.TestCase):
    """P1 的写入端与 P3 的摘录校验（读取端在 l2fact 的单测里已覆盖）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rl-l2sq-")
        self.root = fixtures.build("F-empty", os.path.join(self.tmp, "c"))
        self.assertEqual(0, run(["init"], self.root).returncode, "init 失败")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _l2(self):
        return os.path.join(self.root, "记忆", "data", "L2", "default.md")

    def _l2_text(self):
        if not os.path.exists(self._l2()):
            return ""
        with open(self._l2(), encoding="utf-8") as f:
            return f.read()

    def _quotes(self):
        path = os.path.join(self.root, "记忆", "data", "state", "l2-quotes.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def _stale(self):
        path = os.path.join(self.root, "记忆", "data", "state", "l2-stale.json")
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def test_slot_written_into_comment(self):
        tid = note(self.root, "第一轮：ControlNet 的注入发生在 UNet 每一层")
        proc = run(["fact-add", "--text", "ControlNet 必须配合 prompt",
                    "--evidence", tid, "--slot", "controlnet.prompt"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)
        raw = [l for l in self._l2_text().splitlines() if l.startswith("- ")]
        self.assertEqual(1, len(raw))
        self.assertIn("; slot: controlnet.prompt -->", raw[0])
        fact = l2fact.parse_fact(raw[0])
        self.assertEqual({"slot": "controlnet.prompt"}, fact["meta"])
        self.assertEqual([tid], fact["ev"])

    def test_invalid_slot_rejected_without_write(self):
        tid = note(self.root, "第一轮")
        proc = run(["fact-add", "--text", "结论", "--evidence", tid,
                    "--slot", "bad key"], self.root)
        self.assertEqual(2, proc.returncode)
        self.assertIn("slot", proc.stderr)
        self.assertFalse(os.path.exists(self._l2()), "非法 slot 仍然写了 L2")

    def test_slot_conflict_visible_and_not_resolved(self):
        t1 = note(self.root, "第一轮：ControlNet 的注入位置")
        t2 = note(self.root, "第二轮：prompt 的作用")
        run(["fact-add", "--text", "ControlNet 必须配合 prompt",
             "--evidence", t1, "--slot", "controlnet.prompt"], self.root)
        run(["fact-add", "--text", "ControlNet 可以不用 prompt",
             "--evidence", t2, "--slot", "controlnet.prompt"], self.root)

        out = run(["fact-list"], self.root).stdout
        self.assertIn("slot 冲突 1 组", out)
        self.assertIn("必须配合", out)
        self.assertIn("可以不用", out)   # 冲突不裁决：两条都照样输出

        proc = run(["verify"], self.root)
        self.assertEqual(0, proc.returncode)
        self.assertIn("[冲突] slot=controlnet.prompt", proc.stdout)
        self.assertIn("2 条并存", proc.stdout)
        self.assertEqual(1, run(["verify", "--conflicts-as-error"], self.root).returncode)
        self.assertEqual(1, len(self._stale()["conflicts"]))

    def test_quote_must_appear_in_excerpt(self):
        tid = note(self.root, "第一轮：ControlNet 的注入发生在 UNet 每一层")
        good = run(["fact-add", "--text", "注入发生在 UNet 每一层",
                    "--evidence", tid, "--quote", "注入发生在 UNet 每一层"], self.root)
        self.assertEqual(0, good.returncode, good.stderr)
        self.assertEqual(1, len(self._quotes()))
        self.assertEqual(tid, self._quotes()[0]["ev"])

        before = self._l2_text()
        bad = run(["fact-add", "--text", "另一条结论", "--evidence", tid,
                   "--quote", "这句话不在记录里"], self.root)
        self.assertEqual(2, bad.returncode)
        self.assertIn("摘录未出现在该轮记录中", bad.stderr)
        self.assertEqual(before, self._l2_text(), "校验失败仍然写了 L2")

    def test_quote_normalizes_whitespace(self):
        tid = note(self.root, "第一轮：ControlNet 的注入发生在 UNet 每一层")
        proc = run(["fact-add", "--text", "注入位置", "--evidence", tid,
                    "--quote", "注入发生在   UNet\n每一层"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)

    def test_quote_requires_single_evidence(self):
        t1 = note(self.root, "第一轮")
        t2 = note(self.root, "第二轮")
        proc = run(["fact-add", "--text", "结论", "--evidence", "%s,%s" % (t1, t2),
                    "--quote", "第一轮"], self.root)
        self.assertEqual(2, proc.returncode)
        self.assertIn("单条", proc.stderr)

    def test_quote_length_limit(self):
        tid = note(self.root, "第一轮")
        proc = run(["fact-add", "--text", "结论", "--evidence", tid,
                    "--quote", "字" * 201], self.root)
        self.assertEqual(2, proc.returncode)
        self.assertIn("1–200", proc.stderr)

    def test_quote_drift_detected(self):
        tid = note(self.root, "第一轮：导数定义")
        text = "导数的几何意义是切线斜率"
        day = "2026-11-30"
        with open(self._l2(), "a", encoding="utf-8") as f:
            f.write("- %s · %s <!-- ev: %s -->\n" % (day, text, tid))
        fac = l2fact.fact_key(day, text, [tid])
        quotes = os.path.join(self.root, "记忆", "data", "state", "l2-quotes.jsonl")
        os.makedirs(os.path.dirname(quotes), exist_ok=True)
        with open(quotes, "a", encoding="utf-8") as f:
            f.write(json.dumps({"v": 1, "fac": fac, "ev": tid,
                                "quote": "这句不在摘录里"}, ensure_ascii=False) + "\n")

        out = run(["fact-list", "--all"], self.root).stdout
        self.assertIn("[stale: quote_drift]", out)
        proc = run(["verify"], self.root)
        self.assertEqual(1, proc.returncode)
        self.assertEqual(["quote_drift"], self._stale()["items"][0]["reasons"])

    def test_orphan_quote_warns(self):
        tid = note(self.root, "第一轮：ControlNet 的注入发生在 UNet 每一层")
        run(["fact-add", "--text", "注入发生在 UNet 每一层", "--evidence", tid,
             "--quote", "注入发生在 UNet 每一层"], self.root)
        # 改正文 → fac 漂移 → 侧车条目找不到对应事实
        raw = [l for l in self._l2_text().splitlines() if l.startswith("- ")][0]
        with open(self._l2(), "w", encoding="utf-8", newline="\n") as f:
            f.write(raw.replace("注入发生在 UNet 每一层", "改过的结论") + "\n")
        proc = run(["verify"], self.root)
        self.assertIn("条 quote 记录找不到对应事实", proc.stdout)
        # 改过正文的事实本身证据齐全，不该被判 stale；漂移的是侧车键
        self.assertEqual([], self._stale()["items"][0]["reasons"])
        self.assertEqual(1, len(self._stale()["orphan_quotes"]))


class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rl-l2-")
        self.root = fixtures.build("F-empty", os.path.join(self.tmp, "c"))
        self.assertEqual(0, run(["init"], self.root).returncode, "init 失败")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _stale(self):
        path = os.path.join(self.root, "记忆", "data", "state", "l2-stale.json")
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def _l2(self):
        return os.path.join(self.root, "记忆", "data", "L2", "default.md")

    def test_fact_list_hides_stale_by_default(self):
        tid = note(self.root, "第一轮：ControlNet 的注入位置")
        self.assertEqual(0, run(["fact-add", "--text", "ControlNet 逐层注入",
                                 "--evidence", tid], self.root).returncode)
        self.assertIn("ControlNet 逐层注入", run(["fact-list"], self.root).stdout)

        self.assertEqual(0, run(["forget", "--turn", tid], self.root).returncode)
        out = run(["fact-list"], self.root).stdout
        self.assertIn("（无可用事实）", out)
        self.assertIn("1 条因证据失效未显示", out)
        self.assertNotIn("ControlNet 逐层注入", out)

        full = run(["fact-list", "--all"], self.root).stdout
        self.assertIn("ControlNet 逐层注入", full)
        self.assertIn("[stale: tombstoned]", full)

    def test_verify_flags_break_and_writes_state(self):
        tid = note(self.root, "第一轮")
        run(["fact-add", "--text", "结论", "--evidence", tid], self.root)
        self.assertEqual(0, run(["verify"], self.root).returncode)

        run(["forget", "--turn", tid], self.root)
        proc = run(["verify"], self.root)
        self.assertEqual(1, proc.returncode)
        self.assertIn("[断链]", proc.stdout)
        self.assertIn("可用 0 条", proc.stdout)

        data = self._stale()
        self.assertEqual(1, data["total"])
        self.assertEqual(0, data["usable"])
        self.assertEqual(1, data["broken"])
        self.assertIn("generated_at", data)
        self.assertIn("meta", data["items"][0])
        self.assertIn("reasons", data["items"][0])

    def test_verify_json_stdout_is_pure_json(self):
        tid = note(self.root, "第一轮")
        run(["fact-add", "--text", "结论", "--evidence", tid], self.root)
        proc = run(["verify", "--json"], self.root)
        self.assertEqual(0, proc.returncode)
        data = json.loads(proc.stdout)   # 人读行若混进 stdout 这里就炸
        self.assertEqual(1, data["total"])
        self.assertEqual(1, data["usable"])

    def test_verify_empty_l2_writes_zero_result(self):
        proc = run(["verify"], self.root)
        self.assertEqual(0, proc.returncode)
        self.assertIn("L2 为空", proc.stdout)
        data = self._stale()
        self.assertEqual(0, data["total"])

    def test_stats_splits_usable_and_broken(self):
        tid = note(self.root, "第一轮")
        run(["fact-add", "--text", "结论", "--evidence", tid], self.root)
        self.assertIn("L2 事实数: 1（可用 1，不可用 0）",
                      run(["stats"], self.root).stdout)
        run(["forget", "--turn", tid], self.root)
        self.assertIn("L2 事实数: 1（可用 0，不可用 1）",
                      run(["stats"], self.root).stdout)

    def test_dangling_evidence_is_evidence_missing(self):
        note(self.root, "第一轮")
        with open(self._l2(), "a", encoding="utf-8") as f:
            f.write("- 2026-11-30 · 悬空结论 <!-- ev: trn_nope -->\n")
        out = run(["fact-list", "--all"], self.root).stdout
        self.assertIn("[stale: evidence_missing]", out)
        self.assertEqual(1, run(["verify"], self.root).returncode)

    def test_conflict_hint_only_when_slot_exists(self):
        tid = note(self.root, "第一轮")
        run(["fact-add", "--text", "结论", "--evidence", tid], self.root)
        self.assertNotIn("slot 冲突", run(["fact-list"], self.root).stdout)

        with open(self._l2(), "a", encoding="utf-8") as f:
            f.write("- 2026-11-30 · 甲 <!-- ev: %s; slot: k1 -->\n" % tid)
            f.write("- 2026-11-30 · 乙 <!-- ev: %s; slot: k1 -->\n" % tid)
        out = run(["fact-list"], self.root).stdout
        self.assertIn("slot 冲突 1 组", out)
        proc = run(["verify"], self.root)
        self.assertIn("[冲突] slot=k1", proc.stdout)
        self.assertEqual(0, proc.returncode)
        self.assertEqual(1, run(["verify", "--conflicts-as-error"], self.root).returncode)


if __name__ == "__main__":
    unittest.main(verbosity=2)
