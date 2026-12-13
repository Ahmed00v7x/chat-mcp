# Ahmed Chat MCP — Self-Hosted WhatsApp MCP Server

A self-hosted, privacy-first **Model Context Protocol (MCP)** server and **CLI** for WhatsApp, powered by a local **Baileys** bridge (`Node.js`) and a zero-dependency **Python** `stdio` JSON-RPC server with SQLite storage, local audio transcription, audit logging, and an instant kill switch.

> **Note:** This repository focuses exclusively on WhatsApp (Telegram support was intentionally omitted).

---

## Key Features
- **Full Messaging & Media:** Send/receive text, files, locations, contacts, `.webp` stickers, polls, and status updates.
- **Search & History:** SQLite-backed persistence (`data/chat.db`), paginated message reading, filtered search, and configurable per-chat memory limits (`WA_MAX_MESSAGES_PER_CHAT`).
- **Group & Channel Management:** Create groups, manage participants (add/remove/promote/demote), update subject/description/picture, invite codes, and channel operations by JID.
- **Chat Controls:** Edit/delete messages, reactions, read receipts, typing/online presence, mute/archive/pin chats, and block/unblock contacts.
- **Local Voice Transcription:** Optional offline audio transcription via `faster-whisper` (`src/transcribe.py`).
- **Safety & Auditability:**
  - Localhost-only bridge (`127.0.0.1:8787`).
  - Dual kill switch (`data/KILL`) enforced by both the MCP server and the bridge.
  - Outbound sends disabled by default unless `ENABLE_SENDS=1` is set.
  - Full operation history logged to `data/audit.log`.

---

## Requirements
- **Python 3.10+** (uses Python standard library only for `src/server.py`, `src/mock_server.py`, and `bin/ahmed-chat.py`)
- **Node.js 18+** and **npm** (for `bridge/`)
- *(Optional)* `faster-whisper` for local voice-note transcription

---

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/Ahmed00v7x/chat-mcp.git
cd chat-mcp

# 2. Install WhatsApp bridge dependencies
cd bridge && npm ci && cd ..

# 3. Start the WhatsApp bridge (localhost only, port 8787)
ENABLE_SENDS=1 WA_BRIDGE_PORT=8787 node bridge/src/index.js
```

> **First-time pairing:** Open `http://127.0.0.1:8787/qr.png` and scan the QR code in WhatsApp, or use `POST /pairing-code` with your phone number.  
> Without `ENABLE_SENDS=1`, all outbound sending tools are rejected by default.

```bash
# 4. Start the MCP server (in another terminal)
python3 src/server.py

# Or use the CLI directly
python3 bin/ahmed-chat.py status
python3 bin/ahmed-chat.py chats --limit 20
```

### Running Tests
```bash
python3 -m unittest discover -s tests -v
node --check bridge/src/index.js
```

---

## Environment Variables

| Variable | Description | Default |
|---|---|---|
| `ENABLE_SENDS` | Enable outbound sends in the bridge (`1` to enable) | Disabled (`0`) |
| `WA_BRIDGE_PORT` | Port for the local Baileys bridge | `8787` |
| `WA_BRIDGE_URL` | Bridge URL used by the MCP server | `http://127.0.0.1:8787` |
| `WA_MAX_MESSAGES_PER_CHAT` | Max messages kept in memory per chat | `5000` |

---

## Project Structure
- `src/server.py` — Production MCP server (JSON-RPC over `stdio`).
- `src/mock_server.py` — Mock MCP server for offline testing without a live WhatsApp session.
- `src/audit.py` — Audit logger and `data/KILL` switch enforcement.
- `src/transcribe.py` — Local audio transcription helper.
- `bridge/src/index.js` — Localhost WhatsApp bridge (`@whiskeysockets/baileys` 6.7.24).
- `bin/ahmed-chat.py` — CLI wrapper for common WhatsApp operations.
- `docs/PLAN.md` — Architecture, storage design, and security model.
- `docs/TOOLS.md` — Full MCP tool reference and known limitations.
- `config.example.json` — Example configuration (no credentials).

---

## Known Limitations
- **Calls:** Baileys 6.7.24 does not support initiating voice/video calls (incoming call events are logged only).
- **Poll Voting:** Poll creation is supported; casting votes programmatically is not supported in Baileys 6.7.24.
- **Status & Channel Listing:** Sending status updates and operating on channels by JID are supported; listing feeds/subscribed channels is not supported.
- **Stickers:** Must be pre-converted to `.webp` (e.g., with `ffmpeg` or `cwebp`).
- **Presence & Edits:** Typing/online presence is temporary per WhatsApp protocol; message editing applies only to your own sent messages.
- **Logout:** Logging out does not automatically delete `data/sessions/whatsapp/` — remove it manually to unlink completely.

---

## License
Released under the [MIT License](LICENSE).
