"""Unit tests for matching actual server token counts to the correct office request."""
import json
import unittest
from unittest.mock import patch

import verify_prefix


class PrefixMeasurements(unittest.TestCase):
    def fake_call(self, port, method, route, body):
        view = json.loads(body["messages"][1]["content"])
        ids = [14, ord(view["case"][0]), 42, ord(view["desk"][0])]
        return json.dumps({"id": view["case"] + view["desk"], "model": body["model"], "prompt_token_ids": ids,
                           "usage": {"prompt_tokens": 4, "completion_tokens": 1},
                           "choices": [{"finish_reason": "stop", "message": {"content": "18"}}]}).encode()

    def test_reports_actual_tokens_and_leaves_absent_counters_unknown(self):
        with patch("verify_prefix.call", side_effect=self.fake_call):
            rows = verify_prefix.run(0)["rows"]
        self.assertEqual([r["same_prefix_as_prime"] for r in rows], [4, 3, 1, 4, 1, 3])
        self.assertTrue(all(r["reported_cached_tokens"] is None for r in rows))

    def test_server_must_return_a_complete_sequence(self):
        def broken(*args):
            obj = json.loads(self.fake_call(*args))
            obj["prompt_token_ids"].pop()
            return json.dumps(obj).encode()
        with patch("verify_prefix.call", side_effect=broken), self.assertRaisesRegex(ValueError, "complete actual"):
            verify_prefix.run(0)
