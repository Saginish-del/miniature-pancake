from __future__ import annotations

import unittest
from radar_benchmark import (
    StageResult,
    build_adversarial_posts,
    build_synthetic_posts,
    build_synthetic_leads,
    parse_args,
    run_benchmark,
    DEFAULT_COUNT,
    DEFAULT_LEADS_COUNT,
    DEFAULT_REDOS_LIMIT_MS,
)


class TestRadarBenchmark(unittest.TestCase):
    def test_stage_result_properties_normal(self):
        res = StageResult(stage="foo", items=10, total_ms=50.0)
        self.assertAlmostEqual(res.ms_per_item, 5.0)
        self.assertAlmostEqual(res.items_per_sec, 200.0)

    def test_stage_result_zero_items(self):
        res = StageResult(stage="foo", items=0, total_ms=50.0)
        self.assertAlmostEqual(res.ms_per_item, 0.0)
        self.assertAlmostEqual(res.items_per_sec, 0.0)

    def test_stage_result_zero_total_ms(self):
        res = StageResult(stage="foo", items=10, total_ms=0.0)
        self.assertAlmostEqual(res.ms_per_item, 0.0)
        self.assertAlmostEqual(res.items_per_sec, 0.0)

    def test_build_adversarial_posts(self):
        adv = build_adversarial_posts()
        self.assertTrue(len(adv) > 0)
        for p in adv:
            self.assertIsInstance(p.text, str)
            self.assertTrue(len(p.text) > 0)

    def test_build_synthetic_posts(self):
        posts = build_synthetic_posts(5)
        self.assertEqual(len(posts), 5)

    def test_build_synthetic_leads(self):
        leads = build_synthetic_leads(5)
        self.assertEqual(len(leads), 5)

    def test_parse_args_defaults(self):
        args = parse_args([])
        self.assertEqual(args.count, DEFAULT_COUNT)
        self.assertEqual(args.leads, DEFAULT_LEADS_COUNT)
        self.assertEqual(args.redos_limit_ms, DEFAULT_REDOS_LIMIT_MS)

    def test_parse_args_custom(self):
        args = parse_args(["--count", "50", "--leads", "25", "--redos-limit-ms", "75.5"])
        self.assertEqual(args.count, 50)
        self.assertEqual(args.leads, 25)
        self.assertEqual(args.redos_limit_ms, 75.5)

    def test_run_benchmark_execution(self):
        code = run_benchmark(count=5, leads_count=5, redos_limit_ms=100.0)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
