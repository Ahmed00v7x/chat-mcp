#!/usr/bin/env python3
"""Mock MCP-style JSON-RPC server over stdio (Phase 1).

Implements initialize / tools/list / tools/call against fixture data.
Mutating tools respect the kill switch; every call is audit-logged.
No network access, no account linking, stdlib only.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit as audit_mod
import mock_backend as backend

MUTATING = {"send_text", "send_file", "send_image", "send_video", "send_voice"}

TOOLS = [
    {"name": "list_chats", "description": "List chats (mock).",
     "inputSchema": {"type": "object", "properties": {
         "platform": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "read_messages", "description": "Read messages from a chat (mock).",
     "inputSchema": {"type": "object", "properties": {
         "chat_id": {"type": "string"}, "limit": {"type": "integer"}},
         "required": ["chat_id"]}},
    {"name": "search_messages", "description": "Search messages (mock).",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"}, "platform": {"type": "string"}},
         "required": ["query"]}},
    {"name": "send_text", "description": "Send a text message (mock, mutating).",
     "inputSchema": {"type": "object", "properties": {
         "platform": {"type": "string"}, "chat_id": {"type": "string"},
         "text": {"type": "string"}}, "required": ["platform", "chat_id", "text"]}},
    {"name": "download_media", "description": "Download media (mock).",
     "inputSchema": {"type": "object", "properties": {
         "platform": {"type": "string"}, "message_id": {"type": "string"}},
         "required": ["platform", "message_id"]}},
    {"name": "transcribe_media", "description": "Transcribe voice/video (mock).",
     "inputSchema": {"type": "object", "properties": {
         "platform": {"type": "string"}, "message_id": {"type": "string"}},
         "required": ["platform", "message_id"]}},
    {"name": "session_status", "description": "Session status (mock, no secrets).",
     "inputSchema": {"type": "object", "properties": {"platform": {"type": "string"}}}},
    {"name": "kill_switch", "description": "Emergency stop control.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["on", "off", "status"]}},
         "required": ["action"]}},
    {"name": "audit_tail", "description": "Recent audit entries.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
]


def call_tool(name, args):
    if name in MUTATING and audit_mod.kill_switch_on():
        audit_mod.audit(name, args, ok=False, detail="blocked: kill switch on")
        return {"ok": False, "error": "kill switch is on"}
    try:
        if name == "list_chats":
            result = {"ok": True, "chats": backend.list_chats(args.get("platform"), args.get("limit", 20))}
        elif name == "read_messages":
            result = {"ok": True, "messages": backend.read_messages(args["chat_id"], args.get("limit", 20))}
        elif name == "search_messages":
            result = {"ok": True, "messages": backend.search_messages(args["query"], args.get("platform"))}
        elif name == "send_text":
            result = {"ok": True, "mock": True, "queued": args["text"][:80]}
        elif name == "download_media":
            msg = backend.get_message(args["message_id"])
            result = ({"ok": True, "mock": True, "media_type": msg["type"]}
                      if msg else {"ok": False, "error": "message not found"})
        elif name == "transcribe_media":
            msg = backend.get_message(args["message_id"])
            result = ({"ok": True, "mock": True, "transcript": "[mock transcript]"}
                      if msg else {"ok": False, "error": "message not found"})
        elif name == "session_status":
            result = {"ok": True, "platform": args.get("platform"), "linked": False, "mock": True}
        elif name == "kill_switch":
            action = args["action"]
            if action == "status":
                result = {"ok": True, "on": audit_mod.kill_switch_on()}
            else:
                result = {"ok": True, "on": audit_mod.set_kill_switch(action == "on")}
        elif name == "audit_tail":
            result = {"ok": True, "entries": audit_mod.audit_tail(args.get("limit", 20))}
        else:
            result = {"ok": False, "error": f"unknown tool: {name}"}
    except Exception as exc:  # keep server alive on bad input
        result = {"ok": False, "error": str(exc)}
    audit_mod.audit(name, args, ok=bool(result.get("ok")), detail=str(result.get("error", "")))
    return result


def handle(req):
    method = req.get("method", "")
    rid = req.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": "2024-11-05",
            "serverInfo": {"name": "ahmed-chat-mcp-mock", "version": "0.1.0"},
            "capabilities": {"tools": {}}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = req.get("params", {})
        result = call_tool(params.get("name", ""), params.get("arguments", {}) or {})
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "isError": not result.get("ok", False)}}
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": -32601, "message": f"method not found: {method}"}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        sys.stdout.write(json.dumps(handle(req), ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
