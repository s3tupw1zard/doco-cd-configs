"""Offline tests for live diagnostic response parsing; no network calls."""
import json
import unittest

from check_go_cache_live import metric, parse_stream


def sse(*events):
    return ("".join("data: " + json.dumps(e) + "\n\n" for e in events)
            + "data: [DONE]\n\n").encode()


class CacheDiagnosticTests(unittest.TestCase):
    def test_stream_preserves_reasoning_and_usage(self):
        raw = sse(
            {"choices": [{"index": 0, "delta": {"reasoning_content": "first "}}]},
            {"choices": [{"index": 0, "delta": {"reasoning_content": "second",
                                                "content": "O"}}]},
            {"choices": [{"index": 0, "delta": {"content": "K"},
                          "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 100,
                "prompt_tokens_details": {"cached_tokens": 95},
                "completion_tokens": 10, "opencode": {"list_cost": 0.01,
                                                        "allowance": 0.012}}})
        result = parse_stream(raw)
        self.assertEqual(result["choices"][0]["message"],
                         {"role": "assistant", "content": "OK",
                          "reasoning_content": "first second"})
        self.assertEqual(metric(result)["cache_hit_pct"], 95)
        self.assertEqual(metric(result)["allowance"], 0.012)

    def test_stream_keeps_go_metadata_from_earlier_usage(self):
        raw = sse(
            {"choices": [{"index": 0, "delta": {"content": "OK"},
                          "finish_reason": "stop"}],
             "usage": {"opencode": {"list_cost": 0.01, "allowance": 0.012}}},
            {"choices": [], "usage": {"prompt_tokens": 100,
                 "completion_tokens": 2, "cost": 0.01}})
        values = metric(parse_stream(raw))
        self.assertEqual(values["usage_cost"], 0.01)
        self.assertEqual(values["list_cost"], 0.01)
        self.assertEqual(values["allowance"], 0.012)
        self.assertEqual(values["go_metadata_sources"], ["usage.opencode"])

    def test_standard_cost_does_not_imply_go_allowance(self):
        values = metric({"usage": {"prompt_tokens": 100, "cost": 0.01}})
        self.assertEqual(values["usage_cost"], 0.01)
        self.assertIsNone(values["allowance"])
        self.assertEqual(values["go_metadata_sources"], [])

    def test_incomplete_stream_rejected(self):
        with self.assertRaises(SystemExit):
            parse_stream(sse({"choices": [{"index": 0, "delta": {},
                                           "finish_reason": "stop"}]}))

    def test_missing_usage_is_not_zero(self):
        self.assertIsNone(metric({"usage": {"prompt_tokens": 100}})["cache_hit_pct"])

    def test_impossible_cache_count_rejected(self):
        with self.assertRaises(SystemExit):
            metric({"usage": {"prompt_tokens": 100,
                              "prompt_tokens_details": {"cached_tokens": 101}}})


if __name__ == "__main__":
    unittest.main()
