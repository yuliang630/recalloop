# -*- coding: utf-8 -*-
"""P4/P5：事实修复通道（fact-rebind / fact-remove）。

背景：forget 之后引用它的 L2 事实会变成 stale，而此前没有任何命令
能把证据重挂回去，verify 就永久为红。这两条命令给的是一个可审计的出口。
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
sys.path.insert(0, os.path.join(PACK, "tests", "fixtures"))

import build as fixtures  # noqa: E402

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


class Repair(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rl-fix-")
        self.root = fixtures.build("F-empty", os.path.join(self.tmp, "c"))
        self.assertEqual(0, run(["init"], self.root).returncode, "init 失败")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- 工具
    def _state(self, name):
        return os.path.join(self.root, "记忆", "data", "state", name)

    def _rows(self, name):
        path = self._state(name)
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def _stale(self):
        with open(self._state("l2-stale.json"), encoding="utf-8") as f:
            return json.load(f)

    def _fac(self, text):
        proc = run(["fact-list", "--json"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)
        for it in json.loads(proc.stdout or "[]"):
            if it["text"] == text:
                return it["fac"]
        self.fail("找不到事实：%s" % text)

    # ---------------------------------------------------------------- rebind
    def test_rebind_restores_usability(self):
        t1 = note(self.root, "第一轮：ControlNet 的注入发生在 UNet 每一层")
        text = "注入发生在 UNet 每一层"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        run(["forget", "--turn", t1], self.root)
        self.assertEqual(1, run(["verify"], self.root).returncode)

        t2 = note(self.root, "第二轮：重讲了一遍 ControlNet 的注入位置")
        proc = run(["fact-rebind", "--fac", fac, "--evidence", t2,
                    "--reason", "旧轮次已删除"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn("已重挂证据", proc.stdout)

        self.assertEqual(0, run(["verify"], self.root).returncode)
        self.assertIn(text, run(["fact-list"], self.root).stdout)
        self.assertEqual([], self._stale()["items"][0]["reasons"])

    def test_rebind_audit_record(self):
        t1 = note(self.root, "第一轮：导数定义")
        text = "导数的几何意义是切线斜率"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        t2 = note(self.root, "第二轮：再讲导数")
        run(["fact-rebind", "--fac", fac, "--evidence", t2,
             "--reason", "补证据"], self.root)

        rows = self._rows("l2-rebind.jsonl")
        self.assertEqual(1, len(rows))
        self.assertEqual(fac, rows[0]["fac"])
        self.assertEqual([t1], rows[0]["old_ev"])
        self.assertEqual(t2, rows[0]["new_ev"])
        self.assertEqual("补证据", rows[0]["reason"])
        self.assertTrue(rows[0]["at"])

    def test_rebind_last_wins(self):
        t1 = note(self.root, "第一轮")
        text = "结论"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        t2 = note(self.root, "第二轮")
        t3 = note(self.root, "第三轮")
        run(["fact-rebind", "--fac", fac, "--evidence", t2], self.root)
        run(["fact-rebind", "--fac", fac, "--evidence", t3], self.root)
        self.assertEqual(2, len(self._rows("l2-rebind.jsonl")))
        proc = run(["verify"], self.root)
        self.assertIn(t3, proc.stdout)
        self.assertEqual(0, proc.returncode)

    def test_rebind_with_quote(self):
        t1 = note(self.root, "第一轮：ControlNet 的注入发生在 UNet 每一层")
        text = "注入发生在 UNet 每一层"
        run(["fact-add", "--text", text, "--evidence", t1,
             "--quote", "注入发生在 UNet 每一层"], self.root)
        fac = self._fac(text)
        t2 = note(self.root, "第二轮：又确认了 UNet 逐层注入这件事")
        proc = run(["fact-rebind", "--fac", fac, "--evidence", t2,
                    "--quote", "UNet 逐层注入"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual(0, run(["verify"], self.root).returncode)
        # 新 quote 挂在 t2 上，旧证据上的 quote 不该再被判 drift
        self.assertEqual([], self._stale()["stale_quotes"])

    def test_rebind_unknown_fac(self):
        t1 = note(self.root, "第一轮")
        proc = run(["fact-rebind", "--fac", "FAC-nope", "--evidence", t1], self.root)
        self.assertEqual(2, proc.returncode)
        self.assertIn("找不到该事实", proc.stderr)
        self.assertEqual([], self._rows("l2-rebind.jsonl"))

    def test_rebind_missing_evidence(self):
        t1 = note(self.root, "第一轮")
        text = "结论"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        proc = run(["fact-rebind", "--fac", fac, "--evidence", "trn_nope"], self.root)
        self.assertEqual(2, proc.returncode)
        self.assertIn("新证据不存在", proc.stderr)
        self.assertEqual([], self._rows("l2-rebind.jsonl"))

    # ---------------------------------------------------------------- remove
    def test_remove_silences_verify_and_hides(self):
        t1 = note(self.root, "第一轮")
        text = "过时的结论"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        run(["forget", "--turn", t1], self.root)
        self.assertEqual(1, run(["verify"], self.root).returncode)

        proc = run(["fact-remove", "--fac", fac, "--reason", "结论不再成立"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual(0, run(["verify"], self.root).returncode)

        out = run(["fact-list"], self.root).stdout
        self.assertNotIn(text, out)
        self.assertIn("1 条已移除", out)
        self.assertIn("[removed]", run(["fact-list", "--all"], self.root).stdout)

    def test_remove_idempotent(self):
        t1 = note(self.root, "第一轮")
        text = "结论"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        run(["fact-remove", "--fac", fac], self.root)
        again = run(["fact-remove", "--fac", fac], self.root)
        self.assertIn("[skip] 已移除", again.stdout)
        self.assertEqual(1, len(self._rows("l2-removed.jsonl")))

    def test_remove_unknown_fac(self):
        proc = run(["fact-remove", "--fac", "FAC-nope"], self.root)
        self.assertEqual(2, proc.returncode)
        self.assertIn("找不到该事实", proc.stderr)

    def test_stats_reports_removed(self):
        t1 = note(self.root, "第一轮")
        text = "结论"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        run(["fact-remove", "--fac", fac], self.root)
        self.assertIn("L2 事实数: 1（可用 0，不可用 0，已移除 1）",
                      run(["stats"], self.root).stdout)

    def test_verify_json_exposes_repair_state(self):
        t1 = note(self.root, "第一轮")
        text = "结论"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        t2 = note(self.root, "第二轮")
        run(["fact-rebind", "--fac", fac, "--evidence", t2], self.root)
        run(["fact-remove", "--fac", fac], self.root)

        proc = run(["verify", "--json"], self.root)
        self.assertEqual(0, proc.returncode)
        data = json.loads(proc.stdout)
        self.assertEqual(1, data["removed"])
        self.assertEqual([fac], data["rebinds"])
        self.assertTrue(data["items"][0]["removed"])

    def test_orphan_rebind_warns(self):
        t1 = note(self.root, "第一轮")
        text = "结论"
        run(["fact-add", "--text", text, "--evidence", t1], self.root)
        fac = self._fac(text)
        t2 = note(self.root, "第二轮")
        run(["fact-rebind", "--fac", fac, "--evidence", t2], self.root)
        # 手改正文 → fac 漂移 → rebind 记录失去对应事实
        l2 = os.path.join(self.root, "记忆", "data", "L2", "default.md")
        with open(l2, encoding="utf-8") as f:
            raw = f.read()
        with open(l2, "w", encoding="utf-8", newline="\n") as f:
            f.write(raw.replace("· 结论 ", "· 改过的结论 "))
        proc = run(["verify"], self.root)
        self.assertIn("条 rebind 记录找不到对应事实", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
