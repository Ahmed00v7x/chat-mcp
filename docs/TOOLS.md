# MCP Tool List — Ahmed Chat MCP v0.4.0 (WhatsApp only)

All tools are WhatsApp tools. **Telegram is excluded** — cancelled by Ahmed
("سيب التلجرام متعملهوش") and not implemented in this package.

Every tool call is audit-logged. **Mutating tools are blocked while the
kill switch is on** (`data/KILL` exists), in both `src/server.py` and the
bridge. Tools marked **(send-gated)** additionally require `ENABLE_SENDS=1`
in the bridge — they transmit a message, receipt, or presence to WhatsApp.
Group/profile/chat-management mutating tools are kill-switch-gated only.

Tools marked **not_supported** are implemented as honest stubs: they return
`{ok: false, error: "not_supported", detail: "..."}` because Baileys 6.7.24
has no API for them. They never fake success.

## Read / search
- `whatsapp_status` — bridge status (no secrets).
- `whatsapp_list_chats(limit)` — recent chats with metadata.
- `whatsapp_get_chat(chat_id)` — chat details + participants (group metadata for groups).
- `whatsapp_search_contacts(query, limit?)` — contacts known from chats/messages; phone-like queries are also verified with `onWhatsApp`.
- `whatsapp_read_messages(chat_id, limit?, before?)` — history, newest first. `before` is an ISO timestamp or message id for pagination; response includes `nextBefore` and `hasMore`.
- `whatsapp_search_messages(query?, chat_id?, kind?, from_me?, from?, to?, media_only?, limit?)` — advanced search over stored messages.
- `whatsapp_blocklist` — blocked contacts.

## Media
- `whatsapp_download_media(chat_id, message_id)` — save to media store, return path + type.
- `whatsapp_describe_media(chat_id, message_id)` — metadata (duration, size, mime) **without** downloading.
- `whatsapp_transcribe_media(chat_id, message_id)` — voice/video audio → text (faster-whisper, local).

## Send (mutating, send-gated)
- `whatsapp_send_text(chat_id, text)`
- `whatsapp_send_file(chat_id, path, kind?, caption?)` — document / image / video / voice note.
- `whatsapp_send_location(chat_id, latitude, longitude, name?, address?)`
- `whatsapp_send_contact(chat_id, phone?, display_name?, vcard?)` — vcard, or phone + name (a vCard is built locally).
- `whatsapp_send_sticker(chat_id, path)` — **.webp only**; other formats return `sticker_must_be_webp` (no conversion in this project).

## Groups (mutating, kill-switch-gated)
- `whatsapp_create_group(subject, participants)`
- `whatsapp_group_metadata(chat_id)` — full metadata + participants.
- `whatsapp_group_participants(chat_id, participants, action)` — `add | remove | promote | demote`.
- `whatsapp_group_update_subject(chat_id, subject)`
- `whatsapp_group_update_description(chat_id, description)`
- `whatsapp_group_update_picture(chat_id, path)` — via Baileys `updateProfilePicture(groupJid, buffer)` (6.7.24 has no separate group-picture API).
- `whatsapp_group_leave(chat_id)`
- `whatsapp_group_invite_code(chat_id)` — code + `https://chat.whatsapp.com/...` link.
- `whatsapp_group_revoke_invite(chat_id)`
- `whatsapp_group_join(code)` — invite code or full link.
- `whatsapp_group_invite_info(code)` — inspect an invite without joining.

## Message ops (mutating, send-gated)
- `whatsapp_edit_message(chat_id, message_id, text)` — your own messages only.
- `whatsapp_delete_message(chat_id, message_id, for_everyone?, delete_media?)` — revoke for everyone, or delete-for-me via app-state patch.
- `whatsapp_react_to_message(chat_id, message_id, emoji)` — empty emoji removes the reaction.
- `whatsapp_mark_read(chat_id, message_ids?)` — read receipts + mark chat read (defaults to the last 20 incoming messages).

## Presence (mutating, send-gated)
- `whatsapp_send_presence(chat_id?, type)` — `typing | paused | recording | available | unavailable`. Typing/recording/available presence is transient — WhatsApp does not allow a persistent fake-online state.

## Chat management (mutating, kill-switch-gated)
- `whatsapp_mute_chat(chat_id, duration_seconds?)` — default 8h; returns `mutedUntil`.
- `whatsapp_unmute_chat(chat_id)`
- `whatsapp_archive_chat(chat_id)` / `whatsapp_unarchive_chat(chat_id)`
- `whatsapp_pin_chat(chat_id)` / `whatsapp_unpin_chat(chat_id)`
- `whatsapp_block_contact(jid)` / `whatsapp_unblock_contact(jid)`

## Status / stories
- `whatsapp_send_status(kind, text?, path?, caption?, audience?, background_color?, font?)` — post text/image/video status (mutating, send-gated). `audience` is an optional list of JIDs for a private status.
- `whatsapp_list_statuses` — **not_supported**: Baileys 6.7.24 has no API to list/fetch other people's statuses.

## Calls
- `whatsapp_call_events` — recent incoming call events seen by the bridge (log only).
- `whatsapp_call_status` — **not_supported for initiating calls**: Baileys 6.7.24 has no call-initiation API. Returns the explanation plus recent call events.

## Channels / newsletters
- `whatsapp_newsletter_follow(jid)` / `whatsapp_newsletter_unfollow(jid)` (mutating, kill-switch-gated)
- `whatsapp_newsletter_metadata(jid)` / `whatsapp_newsletter_messages(jid, count?)` / `whatsapp_newsletter_subscribers(jid)`
- `whatsapp_newsletter_mute(jid)` / `whatsapp_newsletter_unmute(jid)` (mutating, kill-switch-gated)
- `whatsapp_newsletter_list` — **not_supported**: Baileys 6.7.24 has no API to enumerate followed channels; use the JID-based tools above.

## Polls
- `whatsapp_create_poll(chat_id, name, options, selectable_count?)` (mutating, send-gated)
- `whatsapp_vote_poll` — **not_supported**: Baileys 6.7.24 can create polls and receive votes, but its `sendMessage` builder has no poll-vote (`pollUpdate`) content type.

## Profile / account
- `whatsapp_update_profile_name(name)` (mutating, kill-switch-gated)
- `whatsapp_update_profile_picture(path)` (mutating, kill-switch-gated)
- `whatsapp_update_about(text)` (mutating, kill-switch-gated)
- `whatsapp_fetch_profile_picture(jid, type?)` — `preview` or `image` URL.
- `whatsapp_fetch_about(jid)` — About / status text.
- `whatsapp_logout` (mutating, kill-switch-gated) — ends the socket session. **Session files are NOT deleted**; delete `data/sessions/whatsapp/` manually to fully unlink.

## Admin / safety
- `kill_switch(action: on|off|status)` — emergency stop for mutating tools.
- `audit_tail(limit?)` — recent audit entries.

## History / retention
- Per-chat in-memory retention is configurable: env `WA_MAX_MESSAGES_PER_CHAT`, default **5000** (was 1000). Messages are also persisted in SQLite (`data/chat.db`) and reloaded on bridge start.
- `whatsapp_read_messages` paginates with `before` (timestamp or message id) and returns `nextBefore` / `hasMore`.
