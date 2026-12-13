"""Tests for the real MCP server (src/server.py) with a mocked bridge.

No network, no WhatsApp account, no real messages. The bridge HTTP layer
is stubbed out; these tests verify tool routing, kill-switch enforcement,
pagination/filter parameter passing, and the honest not_supported tools.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("AHMED_CHAT_MCP_DATA", tempfile.mkdtemp(prefix="ahmed-chat-mcp-test-"))

import audit as audit_mod  # noqa: E402
import server  # noqa: E402

CALLS = []


def fake_http_json(method, path, body=None):
    """Stand-in for the bridge: records the call and returns canned data."""
    CALLS.append((method, path, body))
    if path.startswith("/status/list") or path.startswith("/newsletter/list"):
        return {"ok": False, "error": "not_supported", "detail": "not available in Baileys 6.7.24"}
    if path.startswith("/call/status"):
        return {"ok": False, "error": "not_supported",
                "detail": "initiating calls is not supported", "recentCalls": []}
    if path.startswith("/poll/vote"):
        return {"ok": False, "error": "not_supported", "detail": "no poll-vote builder"}
    if path.startswith("/messages"):
        return {"messages": [{"id": "m1", "text": "hi"}], "nextBefore": None,
                "hasMore": False, "totalKnown": 1}
    if path.startswith("/search"):
        return {"results": [], "total": 0}
    if path.startswith("/media/describe"):
        return {"ok": True, "hasMedia": True, "kind": "voice",
                "mimetype": "audio/ogg", "bytes": 1234, "seconds": 5}
    if path.startswith("/chat"):
        return {"chat": {"id": "x", "isGroup": False, "participants": []}}
    if path.startswith("/contacts/search"):
        return {"contacts": [], "onWhatsApp": None}
    if path.startswith("/group/invite"):
        return {"ok": True, "code": "ABC", "link": "https://chat.whatsapp.com/ABC"}
    if path.startswith("/calls"):
        return {"calls": []}
    if path.startswith("/blocklist"):
        return {"blocked": []}
    return {"ok": True}


server.http_json = fake_http_json


def call(name, args=None):
    resp = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": name, "arguments": args or {}}})
    return json.loads(resp["result"]["content"][0]["text"])


def tool_names():
    resp = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return {t["name"] for t in resp["result"]["tools"]}


class ServerTests(unittest.TestCase):
    def setUp(self):
        CALLS.clear()
        audit_mod.set_kill_switch(False)

    def test_no_telegram_tools(self):
        names = tool_names()
        self.assertFalse(any("telegram" in n for n in names))

    def test_new_tools_present(self):
        names = tool_names()
        for expected in [
            "whatsapp_get_chat", "whatsapp_search_contacts", "whatsapp_describe_media",
            "whatsapp_create_group", "whatsapp_group_metadata", "whatsapp_group_participants",
            "whatsapp_group_update_subject", "whatsapp_group_update_description",
            "whatsapp_group_update_picture", "whatsapp_group_leave",
            "whatsapp_group_invite_code", "whatsapp_group_revoke_invite",
            "whatsapp_group_join", "whatsapp_group_invite_info",
            "whatsapp_edit_message", "whatsapp_delete_message", "whatsapp_react_to_message",
            "whatsapp_mark_read", "whatsapp_send_presence",
            "whatsapp_mute_chat", "whatsapp_unmute_chat",
            "whatsapp_archive_chat", "whatsapp_unarchive_chat",
            "whatsapp_pin_chat", "whatsapp_unpin_chat",
            "whatsapp_block_contact", "whatsapp_unblock_contact", "whatsapp_blocklist",
            "whatsapp_send_status", "whatsapp_list_statuses",
            "whatsapp_call_events", "whatsapp_call_status",
            "whatsapp_newsletter_list", "whatsapp_newsletter_follow",
            "whatsapp_newsletter_unfollow", "whatsapp_newsletter_metadata",
            "whatsapp_newsletter_messages", "whatsapp_newsletter_subscribers",
            "whatsapp_newsletter_mute", "whatsapp_newsletter_unmute",
            "whatsapp_create_poll", "whatsapp_vote_poll",
            "whatsapp_update_profile_name", "whatsapp_update_profile_picture",
            "whatsapp_update_about", "whatsapp_fetch_profile_picture", "whatsapp_fetch_about",
            "whatsapp_send_location", "whatsapp_send_contact", "whatsapp_send_sticker",
            "whatsapp_logout",
        ]:
            self.assertIn(expected, names, expected)

    def test_kill_switch_blocks_every_mutating_tool(self):
        # Minimal args per tool; the kill switch must fire before the bridge.
        args_for = {
            "whatsapp_send_text": {"chat_id": "1@s.whatsapp.net", "text": "hi"},
            "whatsapp_send_file": {"chat_id": "1@s.whatsapp.net", "path": "/tmp/x.pdf"},
            "whatsapp_send_location": {"chat_id": "1@s.whatsapp.net", "latitude": 30.0, "longitude": 31.0},
            "whatsapp_send_contact": {"chat_id": "1@s.whatsapp.net", "phone": "201000000000"},
            "whatsapp_send_sticker": {"chat_id": "1@s.whatsapp.net", "path": "/tmp/x.webp"},
            "whatsapp_create_group": {"subject": "g", "participants": ["1@s.whatsapp.net"]},
            "whatsapp_group_participants": {"chat_id": "1@g.us", "participants": ["2@s.whatsapp.net"], "action": "add"},
            "whatsapp_group_update_subject": {"chat_id": "1@g.us", "subject": "s"},
            "whatsapp_group_update_description": {"chat_id": "1@g.us", "description": "d"},
            "whatsapp_group_update_picture": {"chat_id": "1@g.us", "path": "/tmp/x.jpg"},
            "whatsapp_group_leave": {"chat_id": "1@g.us"},
            "whatsapp_group_revoke_invite": {"chat_id": "1@g.us"},
            "whatsapp_group_join": {"code": "ABC"},
            "whatsapp_edit_message": {"chat_id": "1@s.whatsapp.net", "message_id": "m1", "text": "x"},
            "whatsapp_delete_message": {"chat_id": "1@s.whatsapp.net", "message_id": "m1"},
            "whatsapp_react_to_message": {"chat_id": "1@s.whatsapp.net", "message_id": "m1", "emoji": "👍"},
            "whatsapp_mark_read": {"chat_id": "1@s.whatsapp.net"},
            "whatsapp_send_presence": {"type": "available"},
            "whatsapp_mute_chat": {"chat_id": "1@s.whatsapp.net"},
            "whatsapp_unmute_chat": {"chat_id": "1@s.whatsapp.net"},
            "whatsapp_archive_chat": {"chat_id": "1@s.whatsapp.net"},
            "whatsapp_unarchive_chat": {"chat_id": "1@s.whatsapp.net"},
            "whatsapp_pin_chat": {"chat_id": "1@s.whatsapp.net"},
            "whatsapp_unpin_chat": {"chat_id": "1@s.whatsapp.net"},
            "whatsapp_block_contact": {"jid": "1@s.whatsapp.net"},
            "whatsapp_unblock_contact": {"jid": "1@s.whatsapp.net"},
            "whatsapp_send_status": {"kind": "text", "text": "hi"},
            "whatsapp_newsletter_follow": {"jid": "1@newsletter"},
            "whatsapp_newsletter_unfollow": {"jid": "1@newsletter"},
            "whatsapp_newsletter_mute": {"jid": "1@newsletter"},
            "whatsapp_newsletter_unmute": {"jid": "1@newsletter"},
            "whatsapp_create_poll": {"chat_id": "1@s.whatsapp.net", "name": "q?", "options": ["a", "b"]},
            "whatsapp_update_profile_name": {"name": "Ahmed"},
            "whatsapp_update_profile_picture": {"path": "/tmp/x.jpg"},
            "whatsapp_update_about": {"text": "hi"},
            "whatsapp_logout": {},
        }
        self.assertEqual(set(args_for), server.MUTATING)
        audit_mod.set_kill_switch(True)
        for name, args in args_for.items():
            result = call(name, args)
            self.assertFalse(result["ok"], name)
            self.assertIn("kill switch", result["error"], name)
        self.assertEqual(CALLS, [], "kill switch must block before any bridge call")
        # Reads still work while the kill switch is on.
        self.assertTrue(call("whatsapp_status", {})["ok"])
        self.assertTrue(call("whatsapp_list_chats", {})["ok"])

    def test_read_messages_pagination_params(self):
        result = call("whatsapp_read_messages",
                      {"chat_id": "1@s.whatsapp.net", "limit": 10, "before": "2026-12-01T00:00:00Z"})
        self.assertTrue(result["ok"])
        method, path, _ = CALLS[-1]
        self.assertEqual(method, "GET")
        self.assertIn("before=2026-12-01T00%3A00%3A00Z", path)
        self.assertIn("limit=10", path)

    def test_search_filters_passed_through(self):
        result = call("whatsapp_search_messages", {
            "query": "hello", "kind": "voice", "from_me": True,
            "from": "2026-12-01", "to": "2026-12-03", "media_only": True})
        self.assertTrue(result["ok"])
        _, path, _ = CALLS[-1]
        for fragment in ["q=hello", "kind=voice", "fromMe=true",
                         "from=2026-12-01", "to=2026-12-03", "mediaOnly=true"]:
            self.assertIn(fragment, path, fragment)

    def test_not_supported_tools(self):
        for name, args in [
            ("whatsapp_list_statuses", {}),
            ("whatsapp_newsletter_list", {}),
            ("whatsapp_call_status", {}),
            ("whatsapp_vote_poll", {"chat_id": "1@s.whatsapp.net", "message_id": "m1",
                                    "selected_options": ["a"]}),
        ]:
            result = call(name, args)
            self.assertFalse(result["ok"], name)
            self.assertEqual(result["error"], "not_supported", name)

    def test_mutating_proxy_calls(self):
        self.assertTrue(call("whatsapp_send_location",
                             {"chat_id": "1@s.whatsapp.net", "latitude": 30.0, "longitude": 31.0})["ok"])
        self.assertEqual(CALLS[-1][:2], ("POST", "/send/location"))
        self.assertTrue(call("whatsapp_logout", {})["ok"])
        self.assertEqual(CALLS[-1][:2], ("POST", "/logout"))
        self.assertTrue(call("whatsapp_describe_media",
                             {"chat_id": "1@s.whatsapp.net", "message_id": "m1"})["ok"])
        self.assertTrue(call("whatsapp_create_poll",
                             {"chat_id": "1@s.whatsapp.net", "name": "q?",
                              "options": ["a", "b"]})["ok"])

    def test_unknown_tool(self):
        result = call("whatsapp_fly_to_moon", {})
        self.assertFalse(result["ok"])
        self.assertIn("unknown tool", result["error"])

    def test_stdio_roundtrip(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "src", "server.py")],
            input='{"jsonrpc":"2.0","id":7,"method":"initialize"}\n',
            capture_output=True, text=True, timeout=10,
            env={**os.environ})
        resp = json.loads(proc.stdout.strip())
        self.assertEqual(resp["id"], 7)
        self.assertEqual(resp["result"]["serverInfo"]["version"], "0.4.0")


if __name__ == "__main__":
    unittest.main()
