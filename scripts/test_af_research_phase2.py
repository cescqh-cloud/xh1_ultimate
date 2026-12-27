"""X-H1 2.15 对焦研究第二阶段离线只读单元测试。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import af_research_phase2 as af2


class TestAfResearchPhase2(unittest.TestCase):
    def test_01_af_priority_and_consumer(self):
        res = af2.af_priority_and_consumer()
        # 5 组选点（框 0/1/2、框外、严格边界）全部符合 0x01AF1994..0x01AF1A88 汇编语义
        self.assertEqual(len(res["priority_simulation"]), 5)
        by_case = {r["case"]: r for r in res["priority_simulation"]}
        self.assertEqual(by_case["hit_box_0"]["hit_indices"], [0])
        self.assertEqual(by_case["hit_box_1"]["hit_indices"], [1])
        self.assertEqual(by_case["hit_box_2"]["hit_indices"], [2])
        self.assertEqual(by_case["outside_all"]["hit_indices"], [])
        self.assertEqual(by_case["edge_exclusive_box_0"]["hit_indices"], [])
        # 0x019518A4 全 seg1 仅 2 处直接调用者
        self.assertEqual(res["af_read_callers"], ["0x19522dc", "0x19522f4"])
        self.assertTrue(any("0x1951b74" in line for line in res["decision_block_disasm"]))

    def test_02_mode0_table_analysis(self):
        res = af2.mode0_table_analysis()
        self.assertEqual(res["fwup_sha256"], af2.FWUP_EXPECTED_SHA256)
        self.assertEqual(res["total_bytes"], 384 * 1024)
        self.assertEqual(res["valid_bytes"], af2.MODE0_EXPECTED_VALID_LEN)
        self.assertEqual(res["tail_ff_bytes"], 109944)
        self.assertTrue(res["tail_all_ff"])
        self.assertEqual(res["total_entries"], 3880)
        self.assertEqual(res["alignment_remainder_bytes"], 32)
        self.assertGreater(len(res["chunks"]), 0)

    def test_03_remap_2x_validation(self):
        res = af2.remap_2x_validation()
        self.assertEqual(len(res["box_cases"]), 8)
        self.assertLessEqual(res["max_box_err_px"], 1.0)
        self.assertEqual(len(res["angle_checks"]), 2)
        for chk in res["angle_checks"]:
            self.assertGreater(chk["unremapped_mad"], 40.0)
            self.assertEqual(chk["remapped_mad"], 0.0)
            self.assertTrue(chk["exact_match"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
