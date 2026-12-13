#!/usr/bin/env python3
"""Real MCP-style JSON-RPC server for Ahmed's WhatsApp bridge.

Proxies tools to the localhost Baileys bridge at 127.0.0.1:8787.
Telegram is intentionally NOT implemented (cancelled by Ahmed:
"سيب التلجرام متعملهوش").

Mutating tools respect the kill switch (data/KILL) in this server and in
the bridge. Tools that transmit a message/receipt/presence additionally
require ENABLE_SENDS=1 in the bridge. Every call is audit-logged.
Tools Baileys 6.7.24 cannot do return {ok: false, error:
"not_supported", detail: ...} instead of fake success — see docs/TOOLS.md.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit as audit_mod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIDGE = os.environ.get("WA_BRIDGE_URL", "http://127.0.0.1:8787")

MUTATING = {
    "whatsapp_send_text", "whatsapp_send_file", "whatsapp_send_location",
    "whatsapp_send_contact", "whatsapp_send_sticker",
    "whatsapp_create_group", "whatsapp_group_participants",
    "whatsapp_group_update_subject", "whatsapp_group_update_description",
    "whatsapp_group_update_picture", "whatsapp_group_leave",
    "whatsapp_group_revoke_invite", "whatsapp_group_join",
    "whatsapp_edit_message", "whatsapp_delete_message",
    "whatsapp_react_to_message", "whatsapp_mark_read",
    "whatsapp_send_presence",
    "whatsapp_mute_chat", "whatsapp_unmute_chat",
    "whatsapp_archive_chat", "whatsapp_unarchive_chat",
    "whatsapp_pin_chat", "whatsapp_unpin_chat",
    "whatsapp_block_contact", "whatsapp_unblock_contact",
    "whatsapp_send_status",
    "whatsapp_newsletter_follow", "whatsapp_newsletter_unfollow",
    "whatsapp_newsletter_mute", "whatsapp_newsletter_unmute",
    "whatsapp_create_poll",
    "whatsapp_update_profile_name", "whatsapp_update_profile_picture",
    "whatsapp_update_about",
    "whatsapp_logout",
}


def _tool(name, description, properties, required=None):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": required or []}}


def _s(desc=""):
    return {"type": "string", "description": desc}


def _i(desc=""):
    return {"type": "integer", "description": desc}


def _b(desc=""):
    return {"type": "boolean", "description": desc}


TOOLS = [
    _tool("whatsapp_status", "WhatsApp bridge status (no secrets).", {}),
    _tool("whatsapp_list_chats", "List recent WhatsApp chats.",
          {"limit": _i("Max chats, default 50.")}),
    _tool("whatsapp_get_chat", "Details + participants for one chat (group metadata when it is a group).",
          {"chat_id": _s("Chat JID or phone number.")}, ["chat_id"]),
    _tool("whatsapp_search_contacts", "Search contacts known from chats/messages by name or number.",
          {"query": _s("Name or phone fragment."), "limit": _i()}, ["query"]),
    _tool("whatsapp_read_messages", "Read messages from a chat, newest first, with pagination.",
          {"chat_id": _s(), "limit": _i("Default 50, max 500."),
           "before": _s("ISO timestamp or message id: return messages older than this cursor.")},
          ["chat_id"]),
    _tool("whatsapp_search_messages", "Search stored messages with filters.",
          {"query": _s("Text substring (optional if other filters are given)."),
           "chat_id": _s(), "kind": _s("text|image|video|voice|audio|document|sticker|contact|location|poll"),
           "from_me": _b(), "from": _s("ISO date/time, earliest."),
           "to": _s("ISO date/time, latest."), "media_only": _b(),
           "limit": _i("Default 200, max 500.")}),
    _tool("whatsapp_download_media", "Download media for a message to the local media store.",
          {"chat_id": _s(), "message_id": _s()}, ["chat_id", "message_id"]),
    _tool("whatsapp_describe_media", "Media metadata (mime, size, duration) without downloading.",
          {"chat_id": _s(), "message_id": _s()}, ["chat_id", "message_id"]),
    _tool("whatsapp_transcribe_media", "Download then locally transcribe a voice/video message.",
          {"chat_id": _s(), "message_id": _s()}, ["chat_id", "message_id"]),
    _tool("whatsapp_send_text", "Send a WhatsApp text message (mutating).",
          {"chat_id": _s(), "text": _s()}, ["chat_id", "text"]),
    _tool("whatsapp_send_file", "Send a file/image/video/voice note (mutating).",
          {"chat_id": _s(), "path": _s("Local file path."),
           "kind": {"type": "string", "enum": ["document", "image", "video", "voice"]},
           "caption": _s()}, ["chat_id", "path"]),
    _tool("whatsapp_send_location", "Send a location (mutating).",
          {"chat_id": _s(), "latitude": {"type": "number"}, "longitude": {"type": "number"},
           "name": _s(), "address": _s()}, ["chat_id", "latitude", "longitude"]),
    _tool("whatsapp_send_contact", "Send a contact card (mutating). Give vcard, or phone + display name.",
          {"chat_id": _s(), "phone": _s(), "display_name": _s(), "vcard": _s()}, ["chat_id"]),
    _tool("whatsapp_send_sticker", "Send a sticker (mutating). File must be .webp — no conversion in this project.",
          {"chat_id": _s(), "path": _s("Local .webp file path.")}, ["chat_id", "path"]),
    _tool("whatsapp_create_group", "Create a group (mutating).",
          {"subject": _s(), "participants": {"type": "array", "items": {"type": "string"}}},
          ["subject", "participants"]),
    _tool("whatsapp_group_metadata", "Full group metadata + participants.",
          {"chat_id": _s("Group JID.")}, ["chat_id"]),
    _tool("whatsapp_group_participants", "Add/remove/promote/demote group participants (mutating).",
          {"chat_id": _s(), "participants": {"type": "array", "items": {"type": "string"}},
           "action": {"type": "string", "enum": ["add", "remove", "promote", "demote"]}},
          ["chat_id", "participants", "action"]),
    _tool("whatsapp_group_update_subject", "Change a group subject (mutating).",
          {"chat_id": _s(), "subject": _s()}, ["chat_id", "subject"]),
    _tool("whatsapp_group_update_description", "Change a group description (mutating).",
          {"chat_id": _s(), "description": _s()}, ["chat_id", "description"]),
    _tool("whatsapp_group_update_picture", "Change a group picture (mutating). Local image path.",
          {"chat_id": _s(), "path": _s()}, ["chat_id", "path"]),
    _tool("whatsapp_group_leave", "Leave a group (mutating).",
          {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_group_invite_code", "Get a group's invite code + link.",
          {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_group_revoke_invite", "Revoke a group's invite code (mutating).",
          {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_group_join", "Join a group via invite code or link (mutating).",
          {"code": _s("Invite code or https://chat.whatsapp.com/... link.")}, ["code"]),
    _tool("whatsapp_group_invite_info", "Info about a group invite code without joining.",
          {"code": _s()}, ["code"]),
    _tool("whatsapp_edit_message", "Edit one of your own sent text messages (mutating).",
          {"chat_id": _s(), "message_id": _s(), "text": _s()}, ["chat_id", "message_id", "text"]),
    _tool("whatsapp_delete_message", "Delete a message (mutating). for_everyone=true sends a revoke; false deletes for me only.",
          {"chat_id": _s(), "message_id": _s(), "for_everyone": _b("Default true."),
           "delete_media": _b()}, ["chat_id", "message_id"]),
    _tool("whatsapp_react_to_message", "React to a message with an emoji (mutating). Empty string removes the reaction.",
          {"chat_id": _s(), "message_id": _s(), "emoji": _s()}, ["chat_id", "message_id", "emoji"]),
    _tool("whatsapp_mark_read", "Mark a chat as read / send read receipts (mutating).",
          {"chat_id": _s(), "message_ids": {"type": "array", "items": {"type": "string"}}},
          ["chat_id"]),
    _tool("whatsapp_send_presence", "Send presence (mutating). typing/paused/recording need a chat; available/unavailable are account-wide. Transient only — WhatsApp does not allow a persistent fake-online state.",
          {"chat_id": _s(), "type": {"type": "string", "enum": ["typing", "paused", "recording", "available", "unavailable"]}},
          ["type"]),
    _tool("whatsapp_mute_chat", "Mute a chat (mutating). duration_seconds default 8h.",
          {"chat_id": _s(), "duration_seconds": _i()}, ["chat_id"]),
    _tool("whatsapp_unmute_chat", "Unmute a chat (mutating).", {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_archive_chat", "Archive a chat (mutating).", {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_unarchive_chat", "Unarchive a chat (mutating).", {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_pin_chat", "Pin a chat (mutating).", {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_unpin_chat", "Unpin a chat (mutating).", {"chat_id": _s()}, ["chat_id"]),
    _tool("whatsapp_block_contact", "Block a contact (mutating).",
          {"jid": _s("Phone number or JID.")}, ["jid"]),
    _tool("whatsapp_unblock_contact", "Unblock a contact (mutating).",
          {"jid": _s("Phone number or JID.")}, ["jid"]),
    _tool("whatsapp_blocklist", "List blocked contacts.", {}),
    _tool("whatsapp_send_status", "Post a status/story: text, image, or video (mutating).",
          {"kind": {"type": "string", "enum": ["text", "image", "video"]},
           "text": _s(), "path": _s("Local image/video file."),
           "caption": _s(), "audience": {"type": "array", "items": {"type": "string"}},
           "background_color": _s("Hex, text statuses."), "font": _i()},
          ["kind"]),
    _tool("whatsapp_list_statuses", "List other people's statuses — NOT SUPPORTED by Baileys 6.7.24; always returns not_supported.",
          {}),
    _tool("whatsapp_call_events", "Recent incoming call events seen by the bridge (log only).", {}),
    _tool("whatsapp_call_status", "Call capability check — initiating calls is NOT SUPPORTED; returns not_supported plus recent call events.",
          {}),
    _tool("whatsapp_newsletter_list", "List followed channels — NOT SUPPORTED by Baileys 6.7.24 (no enumeration API); always returns not_supported.",
          {}),
    _tool("whatsapp_newsletter_follow", "Follow a channel by JID (mutating).",
          {"jid": _s("Channel JID, e.g. 123...@newsletter.")}, ["jid"]),
    _tool("whatsapp_newsletter_unfollow", "Unfollow a channel by JID (mutating).",
          {"jid": _s()}, ["jid"]),
    _tool("whatsapp_newsletter_metadata", "Channel metadata by JID.",
          {"jid": _s()}, ["jid"]),
    _tool("whatsapp_newsletter_messages", "Fetch recent channel messages by JID.",
          {"jid": _s(), "count": _i("Default 20, max 100.")}, ["jid"]),
    _tool("whatsapp_newsletter_subscribers", "Channel subscribers (owner view).",
          {"jid": _s()}, ["jid"]),
    _tool("whatsapp_newsletter_mute", "Mute a channel (mutating).", {"jid": _s()}, ["jid"]),
    _tool("whatsapp_newsletter_unmute", "Unmute a channel (mutating).", {"jid": _s()}, ["jid"]),
    _tool("whatsapp_create_poll", "Create a poll (mutating).",
          {"chat_id": _s(), "name": _s("Question."), "options": {"type": "array", "items": {"type": "string"}},
           "selectable_count": _i("Default 1.")}, ["chat_id", "name", "options"]),
    _tool("whatsapp_vote_poll", "Vote in a poll — NOT SUPPORTED by Baileys 6.7.24 (no send-side poll-vote builder); always returns not_supported.",
          {"chat_id": _s(), "message_id": _s(), "selected_options": {"type": "array", "items": {"type": "string"}}},
          ["chat_id", "message_id"]),
    _tool("whatsapp_update_profile_name", "Change your profile name (mutating).",
          {"name": _s()}, ["name"]),
    _tool("whatsapp_update_profile_picture", "Change your profile picture (mutating). Local image path.",
          {"path": _s()}, ["path"]),
    _tool("whatsapp_update_about", "Change your About / status text (mutating).",
          {"text": _s()}, ["text"]),
    _tool("whatsapp_fetch_profile_picture", "Get a profile picture URL (preview or full image).",
          {"jid": _s(), "type": {"type": "string", "enum": ["preview", "image"]}}, ["jid"]),
    _tool("whatsapp_fetch_about", "Get someone's About / status text.",
          {"jid": _s()}, ["jid"]),
    _tool("whatsapp_logout", "Log out / end the WhatsApp session (mutating). Session files are NOT deleted automatically; delete data/sessions/whatsapp/ manually to fully unlink.",
          {}),
    _tool("kill_switch", "Emergency stop control for mutating tools.",
          {"action": {"type": "string", "enum": ["on", "off", "status"]}}, ["action"]),
    _tool("audit_tail", "Recent audit entries.", {"limit": _i("Default 20.")}),
]


def http_json(method, path, body=None):
    url = BRIDGE + path
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        payload = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(payload)
        except Exception:
            parsed = {"error": payload}
        raise RuntimeError(f"bridge_http_{exc.code}: {parsed.get('error', payload)}")


def _get(path, params=None):
    if params:
        params = {k: v for k, v in params.items() if v is not None}
        if params:
            path += "?" + urllib.parse.urlencode(params, doseq=True)
    return http_json("GET", path)


def _post(path, body=None):
    return http_json("POST", path, body or {})


def transcribe_path(path):
    venv_python = os.path.join(ROOT, ".venv", "bin", "python")
    python = venv_python if os.path.isfile(venv_python) else sys.executable
    script = os.path.join(ROOT, "src", "transcribe.py")
    proc = subprocess.run([python, script, path], capture_output=True, text=True, timeout=600)
    out = (proc.stdout or "").strip().splitlines()
    if not out:
        return {"ok": False, "error": (proc.stderr or "transcription_failed")[-500:]}
    try:
        return json.loads(out[-1])
    except Exception:
        return {"ok": False, "error": "bad_transcription_output"}


def call_tool(name, args):
    args = args or {}
    if name in MUTATING and audit_mod.kill_switch_on():
        audit_mod.audit(name, args, ok=False, detail="blocked: kill switch on")
        return {"ok": False, "error": "kill switch is on"}
    try:
        # ---- read-only ----
        if name == "whatsapp_status":
            result = {"ok": True, **_get("/status")}
        elif name == "whatsapp_list_chats":
            result = {"ok": True, **_get("/chats", {"limit": int(args.get("limit", 50))})}
        elif name == "whatsapp_get_chat":
            result = {"ok": True, **_get("/chat", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_search_contacts":
            result = {"ok": True, **_get("/contacts/search", {"q": args["query"], "limit": int(args.get("limit", 50))})}
        elif name == "whatsapp_read_messages":
            result = {"ok": True, **_get("/messages", {
                "chatId": args["chat_id"], "limit": int(args.get("limit", 50)),
                "before": args.get("before")})}
        elif name == "whatsapp_search_messages":
            result = {"ok": True, **_get("/search", {
                "q": args.get("query", ""), "chatId": args.get("chat_id"),
                "kind": args.get("kind"),
                "fromMe": (str(args["from_me"]).lower() if args.get("from_me") is not None else None),
                "from": args.get("from"), "to": args.get("to"),
                "mediaOnly": (str(args["media_only"]).lower() if args.get("media_only") is not None else None),
                "limit": int(args.get("limit", 200))})}
        elif name == "whatsapp_download_media":
            result = {"ok": True, **_post("/media/download", {
                "chatId": args["chat_id"], "messageId": args["message_id"]})}
        elif name == "whatsapp_describe_media":
            result = {"ok": True, **_get("/media/describe", {
                "chatId": args["chat_id"], "messageId": args["message_id"]})}
        elif name == "whatsapp_transcribe_media":
            downloaded = _post("/media/download", {
                "chatId": args["chat_id"], "messageId": args["message_id"]})
            transcript = transcribe_path(downloaded["path"])
            result = {"ok": bool(transcript.get("ok")), "media": downloaded, "transcript": transcript}
            if not transcript.get("ok"):
                result["error"] = transcript.get("error", "transcription_failed")
        elif name == "whatsapp_group_metadata":
            result = {"ok": True, **_get("/group", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_group_invite_code":
            result = {"ok": True, **_get("/group/invite", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_group_invite_info":
            result = {"ok": True, **_post("/group/invite-info", {"code": args["code"]})}
        elif name == "whatsapp_blocklist":
            result = {"ok": True, **_get("/blocklist")}
        elif name == "whatsapp_list_statuses":
            result = _get("/status/list")
        elif name == "whatsapp_call_events":
            result = {"ok": True, **_get("/calls")}
        elif name == "whatsapp_call_status":
            result = _get("/call/status")
        elif name == "whatsapp_newsletter_list":
            result = _get("/newsletter/list")
        elif name == "whatsapp_newsletter_metadata":
            result = {"ok": True, **_get("/newsletter/metadata", {"jid": args["jid"]})}
        elif name == "whatsapp_newsletter_messages":
            result = {"ok": True, **_get("/newsletter/messages", {
                "jid": args["jid"], "count": int(args.get("count", 20))})}
        elif name == "whatsapp_newsletter_subscribers":
            result = {"ok": True, **_get("/newsletter/subscribers", {"jid": args["jid"]})}
        elif name == "whatsapp_fetch_profile_picture":
            result = {"ok": True, **_get("/profile/picture", {
                "jid": args["jid"], "type": args.get("type", "preview")})}
        elif name == "whatsapp_fetch_about":
            result = {"ok": True, **_get("/profile/about", {"jid": args["jid"]})}
        # ---- mutating ----
        elif name == "whatsapp_send_text":
            result = {"ok": True, **_post("/send/text", {
                "chatId": args["chat_id"], "text": args["text"]})}
        elif name == "whatsapp_send_file":
            result = {"ok": True, **_post("/send/file", {
                "chatId": args["chat_id"], "path": args["path"],
                "kind": args.get("kind", "document"), "caption": args.get("caption", "")})}
        elif name == "whatsapp_send_location":
            result = {"ok": True, **_post("/send/location", {
                "chatId": args["chat_id"], "latitude": args["latitude"],
                "longitude": args["longitude"], "name": args.get("name"),
                "address": args.get("address")})}
        elif name == "whatsapp_send_contact":
            result = {"ok": True, **_post("/send/contact", {
                "chatId": args["chat_id"], "phone": args.get("phone"),
                "displayName": args.get("display_name"), "vcard": args.get("vcard")})}
        elif name == "whatsapp_send_sticker":
            result = {"ok": True, **_post("/send/sticker", {
                "chatId": args["chat_id"], "path": args["path"]})}
        elif name == "whatsapp_create_group":
            result = {"ok": True, **_post("/group/create", {
                "subject": args["subject"], "participants": args["participants"]})}
        elif name == "whatsapp_group_participants":
            result = {"ok": True, **_post("/group/participants", {
                "chatId": args["chat_id"], "participants": args["participants"],
                "action": args["action"]})}
        elif name == "whatsapp_group_update_subject":
            result = {"ok": True, **_post("/group/subject", {
                "chatId": args["chat_id"], "subject": args["subject"]})}
        elif name == "whatsapp_group_update_description":
            result = {"ok": True, **_post("/group/description", {
                "chatId": args["chat_id"], "description": args["description"]})}
        elif name == "whatsapp_group_update_picture":
            result = {"ok": True, **_post("/group/picture", {
                "chatId": args["chat_id"], "path": args["path"]})}
        elif name == "whatsapp_group_leave":
            result = {"ok": True, **_post("/group/leave", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_group_revoke_invite":
            result = {"ok": True, **_post("/group/revoke-invite", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_group_join":
            result = {"ok": True, **_post("/group/join", {"code": args["code"]})}
        elif name == "whatsapp_edit_message":
            result = {"ok": True, **_post("/message/edit", {
                "chatId": args["chat_id"], "messageId": args["message_id"],
                "text": args["text"]})}
        elif name == "whatsapp_delete_message":
            result = {"ok": True, **_post("/message/delete", {
                "chatId": args["chat_id"], "messageId": args["message_id"],
                "forEveryone": args.get("for_everyone", True),
                "deleteMedia": args.get("delete_media", False)})}
        elif name == "whatsapp_react_to_message":
            result = {"ok": True, **_post("/message/react", {
                "chatId": args["chat_id"], "messageId": args["message_id"],
                "emoji": args["emoji"]})}
        elif name == "whatsapp_mark_read":
            result = {"ok": True, **_post("/message/read", {
                "chatId": args["chat_id"], "messageIds": args.get("message_ids")})}
        elif name == "whatsapp_send_presence":
            result = {"ok": True, **_post("/presence", {
                "chatId": args.get("chat_id"), "type": args["type"]})}
        elif name == "whatsapp_mute_chat":
            result = {"ok": True, **_post("/chat/mute", {
                "chatId": args["chat_id"], "durationSeconds": args.get("duration_seconds")})}
        elif name == "whatsapp_unmute_chat":
            result = {"ok": True, **_post("/chat/unmute", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_archive_chat":
            result = {"ok": True, **_post("/chat/archive", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_unarchive_chat":
            result = {"ok": True, **_post("/chat/unarchive", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_pin_chat":
            result = {"ok": True, **_post("/chat/pin", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_unpin_chat":
            result = {"ok": True, **_post("/chat/unpin", {"chatId": args["chat_id"]})}
        elif name == "whatsapp_block_contact":
            result = {"ok": True, **_post("/contact/block", {"jid": args["jid"]})}
        elif name == "whatsapp_unblock_contact":
            result = {"ok": True, **_post("/contact/unblock", {"jid": args["jid"]})}
        elif name == "whatsapp_send_status":
            result = {"ok": True, **_post("/status/send", {
                "kind": args["kind"], "text": args.get("text"), "path": args.get("path"),
                "caption": args.get("caption"), "audience": args.get("audience"),
                "backgroundColor": args.get("background_color"), "font": args.get("font")})}
        elif name == "whatsapp_newsletter_follow":
            result = {"ok": True, **_post("/newsletter/follow", {"jid": args["jid"]})}
        elif name == "whatsapp_newsletter_unfollow":
            result = {"ok": True, **_post("/newsletter/unfollow", {"jid": args["jid"]})}
        elif name == "whatsapp_newsletter_mute":
            result = {"ok": True, **_post("/newsletter/mute", {"jid": args["jid"]})}
        elif name == "whatsapp_newsletter_unmute":
            result = {"ok": True, **_post("/newsletter/unmute", {"jid": args["jid"]})}
        elif name == "whatsapp_create_poll":
            result = {"ok": True, **_post("/poll/create", {
                "chatId": args["chat_id"], "name": args["name"],
                "options": args["options"], "selectableCount": args.get("selectable_count", 1)})}
        elif name == "whatsapp_vote_poll":
            result = _post("/poll/vote", {
                "chatId": args["chat_id"], "messageId": args["message_id"],
                "selectedOptions": args.get("selected_options")})
        elif name == "whatsapp_update_profile_name":
            result = {"ok": True, **_post("/profile/name", {"name": args["name"]})}
        elif name == "whatsapp_update_profile_picture":
            result = {"ok": True, **_post("/profile/picture", {"path": args["path"]})}
        elif name == "whatsapp_update_about":
            result = {"ok": True, **_post("/profile/about", {"text": args["text"]})}
        elif name == "whatsapp_logout":
            result = {"ok": True, **_post("/logout")}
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
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    audit_mod.audit(name, args, ok=bool(result.get("ok")), detail=str(result.get("error", "")))
    return result


def handle(req):
    method = req.get("method", "")
    rid = req.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": "2024-11-05",
            "serverInfo": {"name": "ahmed-chat-mcp", "version": "0.4.0"},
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
