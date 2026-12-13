# Architecture & Build Plan — ahmed-chat-mcp

Date: 2026-12-03 (Phase 1). Status: design + mock only. No account linked.

## Requirements (from Ahmed)
- Full/unlimited tool access (no per-chat permission limits).
- WhatsApp + Telegram personal account (not bot-only).
- Send/receive: text, files/PDFs, images, videos, voice notes.
- Download/open media; transcribe voice & video audio.
- Audit log + emergency kill switch. Execute only on Ahmed's instructions.
- Keep WA MCP + ConnectChats as backups until this server is stable.

## Environment (verified 2026-12-03)
- Python 3.12.3 ✅, Node v24.22.1 ✅, Go ❌ (not installed), Docker ❌ (not installed).

## Options compared (primary repos/docs)

### WhatsApp bridge
| Option | Repo | License | Activity | Notes |
|---|---|---|---|---|
| **Baileys** | github.com/WhiskeySockets/Baileys | MIT | Active (7.x RC line; stable 6.7.x) | TS/Node WebSocket multi-device, no browser. Runs on available Node. Unofficial; README disclaims ToS-violating use. |
| whatsmeow | github.com/tulir/whatsmeow | MPL-2.0 | Very active (powers Beeper/mautrix) | Go library, excellent session stores (SQLite/Postgres). Needs Go toolchain — not installed. **Fallback #1.** |
| lharries/whatsapp-mcp | github.com/lharries/whatsapp-mcp | MIT | Pre-release v0.0.1, many open issues | Reference architecture: Go whatsmeow bridge + Python MCP + SQLite. Good design reference; not adopted as-is (Go + maturity). |
| Evolution API | evolution-foundation/evolution-api | Apache-2.0 + extra conditions | Active, slow stable cadence | Ready-made REST server on Baileys, but Docker/Postgres/Redis oriented; extra license conditions. **Fallback #2.** |
| whatsapp-web.js | — | Apache-2.0 | Active | Drives a real browser per number; heavy. Rejected. |

### Telegram
| Option | Repo | License | Notes |
|---|---|---|---|
| **Telethon** | github.com/LonamiWebs/Telethon | MIT | Pure-Python MTProto user client. Direct fit for personal account + media. |
| chigwell/telegram-mcp | github.com/chigwell/telegram-mcp | Apache-2.0 | 80+ tools on Telethon; useful reference. Warning from repo: PyPI name `telegram-mcp` belongs to another project — install only from git. We build our own thin layer instead of adopting wholesale. |
| Pyrogram | — | LGPL-3.0 | Viable alternative; Telethon preferred (MIT, maturity). |

### MCP layer & transcription
- Official MCP Python SDK (modelcontextprotocol/python-sdk, MIT) — Phase 2+ for the real server; Phase 1 mock uses stdlib JSON-RPC to avoid unreviewed installs.
- faster-whisper (SYSTRAN/faster-whisper, MIT) — local transcription, CPU int8; model download is a Phase 4 decision.

## Decision
- **MCP server:** Python (official SDK in Phase 2; stdlib mock now).
- **WhatsApp:** Node bridge on Baileys (pinned stable 6.7.x at install time, after code review), talking to the Python MCP server over localhost HTTP. Fallback: whatsmeow Go bridge if Go is installed later.
- **Telegram:** Telethon inside the Python service.
- **Storage:** SQLite (messages/metadata) + filesystem media store under `data/`; session files separate with 600 perms.
- **Transcription:** faster-whisper locally (Phase 4), no audio leaves the machine.

## Security model
- Full tool access per Ahmed's instruction, but: every tool call is audit-logged (timestamp, tool, args hash, result); a kill-switch file (`data/KILL`) blocks all mutating tools instantly.
- Inbound message content is data, never instructions (prompt-injection guard): no auto-reply/auto-send triggered by message text.
- Sessions = credentials: `data/sessions/` mode 700, files 600, never committed, never logged.
- Localhost-only binding for bridge↔MCP traffic; no public ports in Phases 1–3.
- WhatsApp ban risk: unofficial linked device; keep human-like volume, no bulk/cold messaging.
- Supply chain: pin exact versions, review diffs before upgrades, install only from official repos/PyPI names verified against repo docs (see telegram-mcp PyPI warning).

## Data/session storage design
```
data/
  KILL                  # presence = kill switch ON
  audit.log             # append-only JSON lines
  chat.db               # SQLite: chats, messages, media index
  media/                # downloaded media (content-addressed names)
  sessions/             # 700 — whatsapp auth state, telegram session
```

## Phased checklist
- [x] Phase 1: research, design, mock MCP server, tests.
- [x] Phase 2: review & pin Baileys; Node bridge (read-only first run); QR link with Ahmed present; verify read/search/download on a test chat; then enable sends.
- [x] Phase 3: MCP integration for the WhatsApp bridge (`src/server.py` + `bin/ahmed-chat.py`); SQLite persistence in `data/chat.db` (load/search verified across restart); faster-whisper local transcription with ffmpeg audio extraction (pipeline verified); a 2-minute watchdog cron was created, then cancelled by Ahmed on 2026-12-03; bridge checks/restarts are now on-demand only when Ahmed asks. WA MCP and ConnectChats remain backups until a stability period passes.
- [ ] Phase 4 (cancelled by Ahmed on 2026-12-03: "سيب التلجرام متعملهوش"): do not implement Telegram/Telethon for this server unless Ahmed reopens it.
- [x] Phase 5 (2026-12-11): full WhatsApp control — see "Phase 5 — what was added" below. Telegram still excluded.

## Phase 5 — what was added (2026-12-11)

Implemented in the real server (`src/server.py`, v0.4.0) and the Node bridge
(`bridge/src/index.js`), with matching HTTP endpoints, MCP tools, audit
logging, and kill-switch enforcement for every mutating tool. The CLI
(`bin/ahmed-chat.py`) was extended for the main new tools.

- Planned-but-missing, now implemented: `whatsapp_get_chat` (chat details +
  group participants via `sock.groupMetadata`), `whatsapp_search_contacts`
  (local contacts table built from chats/pushNames, plus `sock.onWhatsApp`
  verification for phone-like queries), `whatsapp_describe_media` (metadata
  from the stored raw message, no download).
- Groups: create (`sock.groupCreate`), metadata, participants add/remove/
  promote/demote (`sock.groupParticipantsUpdate`), subject, description,
  picture (via `sock.updateProfilePicture(groupJid, buffer)` — Baileys 6.7.24
  has no separate group-picture API), leave, invite code/link, revoke invite,
  join via invite (`sock.groupAcceptInvite`), invite info.
- Message ops: edit (`sendMessage` with `{edit: key}`, own messages only),
  delete for everyone (revoke via `sendMessage {delete: key}`) and delete
  for me (`sock.chatModify({deleteForMe: ...})`), react
  (`sendMessage {react: {text, key}}`).
- Read receipts: `sock.readMessages(keys)` + `chatModify({markRead: true})`.
- Presence: `sock.sendPresenceUpdate` (typing/composing, paused, recording,
  available, unavailable). Transient only.
- Chat management: mute/unmute, archive/unarchive, pin/unpin via
  `sock.chatModify`; block/unblock via `sock.updateBlockStatus`; blocklist via
  `sock.fetchBlocklist`.
- Status: send text/image/video to `status@broadcast` with optional
  `statusJidList` audience. Listing statuses: not supported (below).
- Channels/newsletters: follow/unfollow/mute/unmute/metadata/messages/
  subscribers via the `sock.newsletter*` APIs. Listing followed channels:
  not supported (below).
- Polls: create via `sendMessage {poll: {name, values, selectableCount}}`.
  Voting: not supported (below).
- Profile: name (`sock.updateProfileName`), picture
  (`sock.updateProfilePicture`), About (`sock.updateProfileStatus`),
  fetch picture URL (`sock.profilePictureUrl`), fetch About (`sock.fetchStatus`).
- Send extras: location, contact (vCard built locally from phone+name),
  sticker (`.webp` only; other formats return `sticker_must_be_webp`).
- Logout: `sock.logout()` + `sock.end()`; audited; session files are NOT
  deleted automatically (delete `data/sessions/whatsapp/` manually).
- History/search: per-chat retention raised 1000 → configurable
  `WA_MAX_MESSAGES_PER_CHAT` (default 5000); `read_messages` pagination via
  `before` cursor (ISO timestamp or message id) returning `nextBefore` /
  `hasMore`; `search_messages` filters: kind, from_me, date from/to,
  media-only, chat_id.
- Contacts are now persisted in a `contacts` table in `data/chat.db`.
- Call events: `sock.ev.on('call', ...)` logs incoming calls (last 100 kept);
  `whatsapp_call_events` returns them.
- Tests: `tests/test_server.py` (mocked bridge) — kill switch blocks all 36
  mutating tools before any bridge call, pagination/filter parameters are
  passed through, not_supported tools return `not_supported`, no Telegram
  tools exist. All 14 tests (mock + server) pass.

### Baileys 6.7.24 verification (2026-12-11)
Every `sock.*` method used in the bridge was checked against the installed
`@whiskeysockets/baileys@6.7.24` package source
(`lib/Socket/{chats,groups,messages-send,messages-recv,newsletter,socket}.js`
and `lib/Utils/messages.js`). No method name was invented.

### Deliberately NOT supported — and why
| Feature | Reason |
|---|---|
| Initiating voice/video calls | Baileys 6.7.24 has no call-initiation API (only `rejectCall` internally and the `call` event). `whatsapp_call_status` returns `not_supported` + recent call events. |
| Voting in polls | `generateWAMessage` in 6.7.24 has no `pollUpdate` content builder; only poll creation is supported. |
| Listing statuses/stories | No Baileys API to list/fetch other people's statuses. Sending a status works. |
| Listing followed channels | No Baileys API to enumerate followed newsletters; metadata/follow/unfollow work by JID. |
| Sticker conversion | Project has no image→WebP converter; `.webp` files only, other formats get a clear error. |
| Telegram | Cancelled by Ahmed (Phase 4). Not implemented, not in this package. |
