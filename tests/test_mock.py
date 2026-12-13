import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ["AHMED_CHAT_MCP_DATA"] = tempfile.mkdtemp(prefix="ahmed-chat-mcp-test-")

import audit as audit_mod  # noqa: E402
import mock_server  # noqa: E402


def call(name, args):
    resp = mock_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": name, "arguments": args}})
    return json.loads(resp["result"]["content"][0]["text"])


class MockServerTests(unittest.TestCase):
    def setUp(self):
        audit_mod.set_kill_switch(False)

    def test_tools_list(self):
        resp = mock_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in resp["result"]["tools"]}
        self.assertIn("send_text", names)
        self.assertIn("transcribe_media", names)

    def test_list_and_search(self):
        self.assertTrue(call("list_chats", {})["ok"])
        hits = call("search_messages", {"query": "question bank"})["messages"]
        self.assertEqual(len(hits), 1)

    def test_kill_switch_blocks_mutating(self):
        self.assertTrue(call("send_text", {"platform": "whatsapp", "chat_id": "mock-wa-1", "text": "hi"})["ok"])
        call("kill_switch", {"action": "on"})
        blocked = call("send_text", {"platform": "whatsapp", "chat_id": "mock-wa-1", "text": "hi"})
        self.assertFalse(blocked["ok"])
        # reads still work while kill switch is on
        self.assertTrue(call("list_chats", {})["ok"])

    def test_audit_written(self):
        call("list_chats", {})
        entries = audit_mod.audit_tail(5)
        self.assertTrue(any(e["tool"] == "list_chats" for e in entries))

    def test_stdio_roundtrip(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "src", "mock_server.py")],
            input='{"jsonrpc":"2.0","id":7,"method":"initialize"}\n',
            capture_output=True, text=True, timeout=10,
            env={**os.environ})
        resp = json.loads(proc.stdout.strip())
        self.assertEqual(resp["id"], 7)
        self.assertEqual(resp["result"]["serverInfo"]["name"], "ahmed-chat-mcp-mock")


if __name__ == "__main__":
    unittest.main()
