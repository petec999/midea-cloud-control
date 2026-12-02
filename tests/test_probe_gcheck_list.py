"""Synthetic tests: no network or real account data."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
from cloud_new_transport import NewCloudClient, NewCloudError, _encrypt_text, _decrypt_text

spec = importlib.util.spec_from_file_location("probe_gcheck", TOOLS / "probe-gcheck-list.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

KEY = b"0123456789abcdef"
IV = b"fedcba9876543210"

class ProbeGroupListTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self):
        client = NewCloudClient("test@example.invalid", "synthetic-only")
        client._session_id = "synthetic"
        client._key, client._iv = KEY, IV
        client._appliances = {"123": {"type": 0xAC}}
        client._api_request = AsyncMock(return_value={
            "returnData": _encrypt_text(json.dumps({
                "errCode": "0", "result": {"groupList": [1, 7]},
            }), KEY, IV)
        })
        return client

    async def test_exact_request_and_one_shot(self):
        client = self.make_client()
        self.assertEqual(await probe.query_once(client, "123"), (1, 7))
        args, kwargs = client._api_request.await_args
        self.assertEqual(args[0], "/v1/app2base/data/transmit/new")
        self.assertEqual(set(args[1]), {"proType", "data"})
        self.assertEqual(json.loads(args[1]["proType"]),
                         {"serviceUrl": "/orac-check/gcheck/gid/list"})
        self.assertEqual(json.loads(_decrypt_text(args[1]["data"], KEY, IV)),
                         {"applianceId": "123"})
        self.assertEqual(kwargs, {"stage": "request"})
        with self.assertRaises(NewCloudError):
            await probe.query_once(client, "123")
        self.assertEqual(client._api_request.await_count, 1)

    async def test_guard_before_network(self):
        client = self.make_client()
        with self.assertRaises(NewCloudError):
            await probe.query_once(client, "124")
        client._appliances["123"]["type"] = 0xA1
        with self.assertRaises(NewCloudError):
            await probe.query_once(client, "123")
        client._appliances["123"]["type"] = 0xAC
        client._iv = None
        with self.assertRaises(NewCloudError):
            await probe.query_once(client, "123")
        client._api_request.assert_not_awaited()

    async def test_missing_and_invalid_replies_are_not_success(self):
        for result in ({}, {"returnData": "bad"}, {
            "returnData": _encrypt_text('{"groupList":["1"]}', KEY, IV)
        }, {
            "returnData": _encrypt_text('{"errCode":"1","result":{"groupList":[1]}}', KEY, IV)
        }):
            with self.subTest(result_kind=list(result)):
                client = self.make_client()
                client._api_request.return_value = result
                with self.assertRaises(NewCloudError):
                    await probe.query_once(client, "123")
                self.assertEqual(client._api_request.await_count, 1)

    async def test_empty_list_is_distinct_from_error(self):
        client = self.make_client()
        client._api_request.return_value = {
            "returnData": _encrypt_text('{"groupList":[]}', KEY, IV)
        }
        self.assertEqual(await probe.query_once(client, "123"), ())

class HttpTraceTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_fixed_endpoint_trace_and_no_body_leak(self):
        trace = probe.GroupRequestTrace()
        other = SimpleNamespace()
        await trace.start(None, other, SimpleNamespace(
            url=SimpleNamespace(path="/v1/user/login/new")))
        await trace.callback("request_headers_sent")(None, other, None)
        self.assertEqual(trace.events, [])
        ctx = SimpleNamespace()
        await trace.start(None, ctx, SimpleNamespace(
            url=SimpleNamespace(path=probe.ENDPOINT)))
        await trace.callback("request_headers_sent")(None, ctx, None)
        for _ in range(2):
            await trace.callback("request_body_chunk_sent")(
                None, ctx, SimpleNamespace(chunk=b"synthetic-private-data"))
        await trace.callback("response_headers_received")(
            None, ctx, SimpleNamespace(response=SimpleNamespace(status=200)))
        self.assertEqual([x["event"] for x in trace.events], [
            "request_started", "request_headers_sent",
            "request_body_chunk_sent", "response_headers_received",
        ])
        self.assertEqual(trace.events[-1]["http_status"], 200)
        self.assertNotIn("synthetic-private-data", json.dumps(trace.events))
