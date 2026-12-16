"""Modal 判题命令构造与依赖检查的离线测试。"""

from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from bench import grade


class SwebenchArgvTest(unittest.TestCase):
    def test_modal_argv_uses_official_backend(self):
        argv = grade._swebench_argv(
            predictions_path=r"H:\bench\preds-demo.jsonl",
            run_id="grade-demo",
            instance_ids=["a__b-1", "c__d-2"],
            max_workers=2,
            timeout=1800,
            modal=True,
        )

        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(argv[1], str(grade.SWEBENCH_MODAL_ENTRY))
        self.assertIn(r"H:\bench\preds-demo.jsonl", argv)
        self.assertIn("grade-demo", argv)
        self.assertEqual(argv[argv.index("--modal") + 1], "true")
        instance_index = argv.index("-i")
        self.assertEqual(argv[instance_index + 1:instance_index + 3], ["a__b-1", "c__d-2"])

    def test_local_argv_has_no_modal_flag(self):
        argv = grade._swebench_argv(
            predictions_path="preds.jsonl",
            run_id="grade-demo",
            instance_ids=["a__b-1"],
            max_workers=2,
            timeout=1800,
            modal=False,
        )

        self.assertNotIn("--modal", argv)

    def test_missing_swebench_has_actionable_error(self):
        with patch("bench.grade.importlib.util.find_spec", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "uv sync --extra bench-modal"):
                grade._require_swebench()
