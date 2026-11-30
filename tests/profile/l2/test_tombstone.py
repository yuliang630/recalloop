# -*- coding: utf-8 -*-
"""P2：L1 删除改为墓碑（原文件不重写），并挡住回填与 note 重录。"""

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
PROBE = os.path.join(PACK, "core", "scripts", "probe.py")
sys.path.insert(0, os.path.join(PACK, "tests", "fixtures"))

import build as fixtures  # noqa: E402

ENV = {k: v for k, v in os.environ.items()
       if k not in ("MEMORY_ROOT", "RECALLOOP_COURSE", "STUDYLOOP_COURSE",
                    "RECALLOOP_SCOPE")}
ENV["PYTHONIOENCODING"] = "utf-8"

TURN = "trn_fixture_0001"


def run(args, cwd):
    return subprocess.run([sys.executable, MEMPY] + args, cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=ENV)


def run_probe(cwd):
    return subprocess.run([sys.executable, PROBE], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=ENV)


class Tombstone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rl-tomb-")
        self.root = fixtures.build("F-l1", os.path.join(self.tmp, "c"))
        self.data = os.path.join(self.root, "记忆", "data")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- 工具
    def _l1_files(self):
        d = os.path.join(self.data, "L1")
        return [os.path.join(d, n) for n in os.listdir(d)
                if n.endswith(".jsonl") and not n.startswith("_")]

    def _l1_raw_lines(self):
        n = 0
        for path in self._l1_files():
            with open(path, encoding="utf-8") as f:
                n += len([l for l in f if l.strip()])
        return n

    def _stone_path(self):
        return os.path.join(self.data, "L1", "_tombstones.jsonl")

    def _stones(self):
        if not os.path.exists(self._stone_path()):
            return []
        with open(self._stone_path(), encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    # ---------------------------------------------------------------- 用例
    def test_original_file_not_rewritten(self):
        path = self._l1_files()[0]
        before = os.path.getsize(path)
        self.assertEqual(0, run(["forget", "--turn", TURN], self.root).returncode)
        self.assertEqual(before, os.path.getsize(path), "L1 原文件被重写了")

    def test_tombstone_record_fields(self):
        run(["forget", "--turn", TURN], self.root)
        rows = self._stones()
        self.assertEqual(1, len(rows))
        rec = rows[0]
        self.assertEqual(TURN, rec["target"])
        self.assertEqual("user-forget", rec["reason"])
        self.assertEqual("default", rec["scope"])
        self.assertEqual("fixture-session", rec["sid"])
        self.assertEqual(["msg-0"], rec["msg_ids"])
        self.assertTrue(rec["at"])
        self.assertEqual("tombstone", rec["type"])

    def test_hidden_from_reads(self):
        run(["forget", "--turn", TURN], self.root)
        self.assertNotIn(TURN, run(["recall"], self.root).stdout)
        self.assertIn("L1 记录数: 2", run(["stats"], self.root).stdout)

    def test_repeat_forget_no_duplicate(self):
        run(["forget", "--turn", TURN], self.root)
        proc = run(["forget", "--turn", TURN], self.root)
        self.assertIn("[skip] 已有墓碑", proc.stdout)
        self.assertEqual(1, len(self._stones()))

    def test_dry_run_writes_nothing(self):
        path = self._l1_files()[0]
        before = os.path.getsize(path)
        proc = run(["forget", "--turn", TURN, "--dry-run"], self.root)
        self.assertEqual(0, proc.returncode)
        self.assertIn("[dry-run]", proc.stdout)
        self.assertFalse(os.path.exists(self._stone_path()))
        self.assertEqual(before, os.path.getsize(path))
        archives = [n for n in os.listdir(os.path.join(self.data, "state"))
                    if n.startswith("forget-archive")]
        self.assertEqual([], archives)

    def test_corrupt_line_tolerated(self):
        os.makedirs(os.path.dirname(self._stone_path()), exist_ok=True)
        with open(self._stone_path(), "w", encoding="utf-8") as f:
            f.write("{这一行不是 JSON\n")
        self.assertEqual(0, run(["forget", "--turn", TURN], self.root).returncode)
        proc = run(["stats"], self.root)
        self.assertEqual(0, proc.returncode)
        self.assertIn("[warn]", proc.stderr)
        self.assertIn("L1 记录数: 2", proc.stdout)

    def test_probe_counts_unchanged(self):
        def counts(out):
            m = re.search(r"L1\s+(\d+) 个文件 / (\d+) 条记录", out)
            self.assertIsNotNone(m, out)
            return int(m.group(1)), int(m.group(2))

        before = counts(run_probe(self.root).stdout)
        run(["forget", "--turn", TURN], self.root)
        after = counts(run_probe(self.root).stdout)
        self.assertEqual(before, after, "probe 把墓碑算进了 L1")

    def test_ingest_replay_blocked_by_tombstone(self):
        """模拟游标丢失后的 --all 补录：墓碑必须挡住同一批消息。"""
        proc = run(["ingest", "--file", "messages.json", "--all"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)
        turn = re.search(r"(trn_\d{8}_[0-9a-f]+)", proc.stdout).group(1)
        self.assertEqual(4, self._l1_raw_lines())

        run(["forget", "--turn", turn], self.root)
        os.remove(os.path.join(self.data, "state", "cursors.json"))

        proc = run(["ingest", "--file", "messages.json", "--all"], self.root)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual(4, self._l1_raw_lines(), "墓碑没挡住回填")

    def test_note_replay_blocked_by_turn_key(self):
        proc = run(["note", "--text", "自述：今天学了导数"], self.root)
        turn = re.search(r"(trn_\d{8}_[0-9a-f]+)", proc.stdout).group(1)
        self.assertEqual(4, self._l1_raw_lines())

        run(["forget", "--turn", turn], self.root)
        again = run(["note", "--text", "自述：今天学了导数"], self.root)
        self.assertEqual(0, again.returncode)
        self.assertIn("墓碑", again.stdout)
        self.assertEqual(4, self._l1_raw_lines(), "note 被重录了")


if __name__ == "__main__":
    unittest.main(verbosity=2)
