#!/usr/bin/env python3
"""CLI for Ahmed's WhatsApp bridge (used by Muse via exec)."""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from server import call_tool  # noqa: E402


def emit(result):
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def main():
    parser = argparse.ArgumentParser(prog="ahmed-chat")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")

    p = sub.add_parser("chats")
    p.add_argument("--limit", type=int, default=50)

    p = sub.add_parser("messages")
    p.add_argument("chat_id")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--before", default=None, help="ISO timestamp or message id cursor")

    p = sub.add_parser("get-chat")
    p.add_argument("chat_id")

    p = sub.add_parser("search-contacts")
    p.add_argument("query")

    p = sub.add_parser("describe-media")
    p.add_argument("chat_id")
    p.add_argument("message_id")

    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--chat-id")
    p.add_argument("--kind")
    p.add_argument("--from-me", action="store_true")
    p.add_argument("--from")
    p.add_argument("--to")
    p.add_argument("--media-only", action="store_true")

    p = sub.add_parser("download")
    p.add_argument("chat_id")
    p.add_argument("message_id")

    p = sub.add_parser("transcribe")
    p.add_argument("chat_id")
    p.add_argument("message_id")

    p = sub.add_parser("send-text")
    p.add_argument("chat_id")
    p.add_argument("text")

    p = sub.add_parser("send-file")
    p.add_argument("chat_id")
    p.add_argument("path")
    p.add_argument("--kind", default="document", choices=["document", "image", "video", "voice"])
    p.add_argument("--caption", default="")

    p = sub.add_parser("send-location")
    p.add_argument("chat_id")
    p.add_argument("latitude", type=float)
    p.add_argument("longitude", type=float)

    p = sub.add_parser("send-sticker")
    p.add_argument("chat_id")
    p.add_argument("path", help="Local .webp file")

    p = sub.add_parser("create-group")
    p.add_argument("subject")
    p.add_argument("participants", nargs="+")

    p = sub.add_parser("group-participants")
    p.add_argument("chat_id")
    p.add_argument("action", choices=["add", "remove", "promote", "demote"])
    p.add_argument("participants", nargs="+")

    p = sub.add_parser("group-invite")
    p.add_argument("chat_id")

    p = sub.add_parser("edit-message")
    p.add_argument("chat_id")
    p.add_argument("message_id")
    p.add_argument("text")

    p = sub.add_parser("delete-message")
    p.add_argument("chat_id")
    p.add_argument("message_id")
    p.add_argument("--for-me", action="store_true", help="Delete for me only (default: for everyone)")

    p = sub.add_parser("react")
    p.add_argument("chat_id")
    p.add_argument("message_id")
    p.add_argument("emoji")

    p = sub.add_parser("mark-read")
    p.add_argument("chat_id")

    p = sub.add_parser("presence")
    p.add_argument("type", choices=["typing", "paused", "recording", "available", "unavailable"])
    p.add_argument("--chat-id")

    for name in ["mute", "unmute", "archive", "unarchive", "pin", "unpin"]:
        p = sub.add_parser(name)
        p.add_argument("chat_id")

    p = sub.add_parser("block")
    p.add_argument("jid")
    p = sub.add_parser("unblock")
    p.add_argument("jid")
    sub.add_parser("blocklist")

    p = sub.add_parser("send-status")
    p.add_argument("--kind", default="text", choices=["text", "image", "video"])
    p.add_argument("--text")
    p.add_argument("--path")

    p = sub.add_parser("create-poll")
    p.add_argument("chat_id")
    p.add_argument("name")
    p.add_argument("options", nargs="+")

    p = sub.add_parser("profile-name")
    p.add_argument("name")
    p = sub.add_parser("profile-about")
    p.add_argument("text")
    p = sub.add_parser("profile-picture")
    p.add_argument("path")

    sub.add_parser("call-events")
    sub.add_parser("call-status")
    sub.add_parser("logout")

    p = sub.add_parser("kill-switch")
    p.add_argument("action", choices=["on", "off", "status"])

    args = parser.parse_args()

    if args.cmd == "status":
        return emit(call_tool("whatsapp_status", {}))
    if args.cmd == "chats":
        return emit(call_tool("whatsapp_list_chats", {"limit": args.limit}))
    if args.cmd == "messages":
        return emit(call_tool("whatsapp_read_messages", {"chat_id": args.chat_id, "limit": args.limit, "before": args.before}))
    if args.cmd == "get-chat":
        return emit(call_tool("whatsapp_get_chat", {"chat_id": args.chat_id}))
    if args.cmd == "search-contacts":
        return emit(call_tool("whatsapp_search_contacts", {"query": args.query}))
    if args.cmd == "describe-media":
        return emit(call_tool("whatsapp_describe_media", {"chat_id": args.chat_id, "message_id": args.message_id}))
    if args.cmd == "search":
        return emit(call_tool("whatsapp_search_messages", {
            "query": args.query, "chat_id": args.chat_id, "kind": args.kind,
            "from_me": args.from_me or None, "from": getattr(args, "from"),
            "to": args.to, "media_only": args.media_only or None}))
    if args.cmd == "download":
        return emit(call_tool("whatsapp_download_media", {"chat_id": args.chat_id, "message_id": args.message_id}))
    if args.cmd == "transcribe":
        return emit(call_tool("whatsapp_transcribe_media", {"chat_id": args.chat_id, "message_id": args.message_id}))
    if args.cmd == "send-text":
        return emit(call_tool("whatsapp_send_text", {"chat_id": args.chat_id, "text": args.text}))
    if args.cmd == "send-file":
        return emit(call_tool("whatsapp_send_file", {
            "chat_id": args.chat_id, "path": args.path, "kind": args.kind, "caption": args.caption}))
    if args.cmd == "send-location":
        return emit(call_tool("whatsapp_send_location", {
            "chat_id": args.chat_id, "latitude": args.latitude, "longitude": args.longitude}))
    if args.cmd == "send-sticker":
        return emit(call_tool("whatsapp_send_sticker", {"chat_id": args.chat_id, "path": args.path}))
    if args.cmd == "create-group":
        return emit(call_tool("whatsapp_create_group", {"subject": args.subject, "participants": args.participants}))
    if args.cmd == "group-participants":
        return emit(call_tool("whatsapp_group_participants", {
            "chat_id": args.chat_id, "participants": args.participants, "action": args.action}))
    if args.cmd == "group-invite":
        return emit(call_tool("whatsapp_group_invite_code", {"chat_id": args.chat_id}))
    if args.cmd == "edit-message":
        return emit(call_tool("whatsapp_edit_message", {
            "chat_id": args.chat_id, "message_id": args.message_id, "text": args.text}))
    if args.cmd == "delete-message":
        return emit(call_tool("whatsapp_delete_message", {
            "chat_id": args.chat_id, "message_id": args.message_id, "for_everyone": not args.for_me}))
    if args.cmd == "react":
        return emit(call_tool("whatsapp_react_to_message", {
            "chat_id": args.chat_id, "message_id": args.message_id, "emoji": args.emoji}))
    if args.cmd == "mark-read":
        return emit(call_tool("whatsapp_mark_read", {"chat_id": args.chat_id}))
    if args.cmd == "presence":
        return emit(call_tool("whatsapp_send_presence", {"chat_id": args.chat_id, "type": args.type}))
    if args.cmd in ("mute", "unmute", "archive", "unarchive", "pin", "unpin"):
        return emit(call_tool(f"whatsapp_{args.cmd}_chat", {"chat_id": args.chat_id}))
    if args.cmd == "block":
        return emit(call_tool("whatsapp_block_contact", {"jid": args.jid}))
    if args.cmd == "unblock":
        return emit(call_tool("whatsapp_unblock_contact", {"jid": args.jid}))
    if args.cmd == "blocklist":
        return emit(call_tool("whatsapp_blocklist", {}))
    if args.cmd == "send-status":
        return emit(call_tool("whatsapp_send_status", {
            "kind": args.kind, "text": args.text, "path": args.path}))
    if args.cmd == "create-poll":
        return emit(call_tool("whatsapp_create_poll", {
            "chat_id": args.chat_id, "name": args.name, "options": args.options}))
    if args.cmd == "profile-name":
        return emit(call_tool("whatsapp_update_profile_name", {"name": args.name}))
    if args.cmd == "profile-about":
        return emit(call_tool("whatsapp_update_about", {"text": args.text}))
    if args.cmd == "profile-picture":
        return emit(call_tool("whatsapp_update_profile_picture", {"path": args.path}))
    if args.cmd == "call-events":
        return emit(call_tool("whatsapp_call_events", {}))
    if args.cmd == "call-status":
        return emit(call_tool("whatsapp_call_status", {}))
    if args.cmd == "logout":
        return emit(call_tool("whatsapp_logout", {}))
    if args.cmd == "kill-switch":
        return emit(call_tool("kill_switch", {"action": args.action}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
