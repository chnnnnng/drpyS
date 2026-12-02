import unittest
from unittest.mock import patch

from scripts.python import auto_source_checker as checker
from scripts.python.drpys_client import HttpJsonError


class AutoSourceCheckerTest(unittest.TestCase):
    def test_parse_engine_filter_ignores_unknown(self):
        self.assertEqual(checker.parse_engine_filter("js, py, bad"), {"js", "py"})
        self.assertEqual(checker.parse_engine_filter(""), set())

    def test_list_sources_builds_paths_and_disabled_set(self):
        payload = {
            "js": ["央视大全[官].js", "_skip.js"],
            "py": ["AppFoo.py"],
            "dr2": [],
            "catvod": [],
            "php": [],
            "disabled": ["spider/js/央视大全[官].js"],
        }
        with patch.object(checker, "admin_json", return_value=payload) as mocked:
            sources, disabled = checker.list_sources("http://host", ("u", "p"), 5, set())
        self.assertEqual([s["path"] for s in sources],
                         ["spider/js/央视大全[官].js", "spider/py/AppFoo.py"])
        self.assertEqual(sources[1]["engine"], "py")
        self.assertEqual(disabled, {"spider/js/央视大全[官].js"})
        self.assertEqual(mocked.call_args.kwargs["timeout"], 5)

    def test_is_usable_strict_mode(self):
        self.assertTrue(checker.is_usable("healthy"))
        self.assertTrue(checker.is_usable("partial"))
        self.assertFalse(checker.is_usable("partial", strict=True))
        self.assertFalse(checker.is_usable("dead"))

    def test_partition_never_verify_skips_push_agent(self):
        sources = [
            {"path": "spider/js/push_agent.js", "engine": "js", "name": "push_agent.js"},
            {"path": "spider/js/a.js", "engine": "js", "name": "a.js"},
        ]
        pending, skipped = checker.partition_never_verify(sources)
        self.assertEqual([s["path"] for s in pending], ["spider/js/a.js"])
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["path"], "spider/js/push_agent.js")
        self.assertEqual(skipped[0]["verdict"], "skipped")
        self.assertIsNone(skipped[0]["change"])

    def test_is_never_verify_by_stem(self):
        self.assertTrue(checker.is_never_verify({"name": "push_agent.js"}))
        self.assertFalse(checker.is_never_verify({"name": "push_agent_v2.js"}))
        self.assertFalse(checker.is_never_verify({"name": ""}))
        self.assertFalse(checker.is_never_verify(None))

    def test_partition_never_verify_output_never_toggled(self):
        # 跳过项 verdict=skipped，plan_changes 必须既不启用也不停用
        _, skipped = checker.partition_never_verify(
            [{"path": "spider/js/push_agent.js", "engine": "js", "name": "push_agent.js"}]
        )
        enable, disable = checker.plan_changes(skipped, set(), strict=True)
        self.assertEqual(enable, [])
        self.assertEqual(disable, [])

    def test_plan_changes_respects_current_state_and_strict(self):
        results = [
            {"path": "spider/js/a.js", "verdict": "healthy", "change": None},
            {"path": "spider/js/b.js", "verdict": "partial", "change": None},
            {"path": "spider/js/c.js", "verdict": "dead", "change": None},
            {"path": "spider/js/d.js", "verdict": "skipped", "change": None},
        ]
        enable, disable = checker.plan_changes(
            results, {"spider/js/b.js"}, strict=False
        )
        self.assertEqual(enable, ["spider/js/b.js"])
        self.assertEqual(disable, ["spider/js/c.js"])
        self.assertEqual(results[1]["change"], "enable")
        self.assertEqual(results[2]["change"], "disable")
        self.assertIsNone(results[3]["change"])

        # 严格模式下 partial 不再启用，而是计入停用
        strict_results = [
            {"path": "spider/js/a.js", "verdict": "partial", "change": None},
        ]
        strict_enable, strict_disable = checker.plan_changes(
            strict_results, set(), strict=True
        )
        self.assertEqual(strict_enable, [])
        self.assertEqual(strict_disable, ["spider/js/a.js"])
        self.assertEqual(strict_results[0]["change"], "disable")

    def test_verify_source_retries_on_409(self):
        delays = []
        responses = [
            HttpJsonError("busy", status=409, data={"error": "busy"}),
            {"success": True, "data": {
                "verdict": "healthy", "okSteps": 4, "totalSteps": 4, "costMs": 321,
            }},
        ]
        with patch.object(checker, "admin_json", side_effect=responses) as mocked:
            item = checker.verify_source(
                "http://host", ("u", "p"),
                {"path": "spider/js/a.js", "engine": "js", "name": "a.js"},
                {"searchKeyword": "爱", "perStepTimeoutMs": 10000, "verifyPlay": False},
                5, 2, sleep_func=lambda seconds: delays.append(seconds),
            )
        self.assertEqual(item["verdict"], "healthy")
        self.assertEqual(item["okSteps"], 4)
        self.assertEqual(delays, [2])
        self.assertEqual(mocked.call_count, 2)

    def test_verify_source_maps_business_error_to_skipped(self):
        error = HttpJsonError(
            "bad request", status=400, data={"success": False, "error": "dr2 不支持"}
        )
        with patch.object(checker, "admin_json", side_effect=error):
            item = checker.verify_source(
                "http://host", ("u", "p"),
                {"path": "spider/js_dr2/a.js", "engine": "dr2", "name": "a.js"},
                {}, 5, 0, sleep_func=lambda seconds: None,
            )
        self.assertEqual(item["verdict"], "skipped")
        self.assertEqual(item["error"], "dr2 不支持")

    def test_apply_changes_splits_into_batches(self):
        paths = [f"spider/js/{i}.js" for i in range(205)]
        responses = [
            {"success": True, "data": {"updated": 200, "skipped": []}},
            {"success": True, "data": {"updated": 5, "skipped": ["spider/js/bad.js"]}},
        ]
        with patch.object(checker, "admin_json", side_effect=responses) as mocked:
            updated, skipped = checker.apply_changes(
                "http://host", ("u", "p"), paths, False, 5, chunk_size=200
            )
        self.assertEqual(updated, 205)
        self.assertEqual(skipped, ["spider/js/bad.js"])
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(len(mocked.call_args_list[0].kwargs["body"]["paths"]), 200)

    def test_parser_defaults(self):
        args = checker.build_parser().parse_args(["--dry-run"])
        self.assertTrue(args.dry_run)
        self.assertEqual(args.limit, 0)
        self.assertEqual(args.timeout_ms, 10000)
        self.assertEqual(args.search_keyword, "爱")
        self.assertFalse(args.strict)


if __name__ == "__main__":
    unittest.main()
