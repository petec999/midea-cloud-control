"""Offline synthetic fixtures for the gcheck group-list model."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from gcheck_group_list import (group_list_parts, candidate_cbc_data,
                               candidate_app2base_fields, parse_group_list)
from cloud_new_transport import _decrypt_text

class GroupListTests(unittest.TestCase):
    def test_exact_inner_parts(self):
        parts = group_list_parts("123")
        self.assertEqual(parts.service_json, '{"serviceUrl":"/orac-check/gcheck/gid/list"}')
        self.assertEqual(parts.request_json, '{"applianceId":"123"}')
        self.assertNotIn("123", repr(parts))

    def test_candidate_cbc_synthetic_round_trip(self):
        key = b"0123456789abcdef"
        iv = b"fedcba9876543210"
        data = candidate_cbc_data("123", key=key, iv=iv)
        self.assertEqual(json.loads(_decrypt_text(data, key, iv)), {"applianceId": "123"})

    def test_candidate_app2base_fields(self):
        key = b"0123456789abcdef"
        iv = b"fedcba9876543210"
        fields = candidate_app2base_fields("123", key=key, iv=iv)
        self.assertEqual(set(fields), {"proType", "data"})
        self.assertEqual(json.loads(fields["proType"]), {
            "serviceUrl": "/orac-check/gcheck/gid/list",
        })
        self.assertEqual(json.loads(_decrypt_text(fields["data"], key, iv)),
                         {"applianceId": "123"})

    def test_reject_invalid_ids(self):
        for value in (True, 123, "", "001", "0", "123/456", "a", "1"*21):
            with self.subTest(value=value), self.assertRaises(ValueError):
                group_list_parts(value)

    def test_group_list(self):
        self.assertEqual(parse_group_list({"groupList":[1,7]}), (1,7))
        self.assertEqual(parse_group_list({"groupList":[]}), ())

    def test_reject_bad_model(self):
        for value in (None, {}, {"groupList":"1"}, {"groupList":[True]},
                      {"groupList":[1,1]}, {"groupList":[-1]},
                      {"groupList":[2**31]}, {"groupList":["1"]},
                      {"groupList":list(range(257))}):
            with self.subTest(value=type(value).__name__), self.assertRaises(ValueError):
                parse_group_list(value)
