# Changelog

All notable changes to this project are documented in this file.

## [0.2.0] - 2026-12-11
### Added
- Full WhatsApp MCP toolset: `get_chat`, `search_contacts`, `describe_media`, group management, message reactions/editing/deletion, presence, chat muting/archiving/pinning, contact blocking, status sending, channels (by JID), polls (creation), and profile updates.
- Pagination support for reading messages and advanced search filters.
- Configurable in-memory message retention per chat (`WA_MAX_MESSAGES_PER_CHAT`, default `5000`).
- Expanded unit test coverage in `tests/test_server.py`.

### Security & Stability
- Restricted `/send/file` paths to block access to `data/sessions/` and sensitive files.
- Switched to direct SQLite queries (`data/chat.db`) instead of loading all raw messages into memory.
- Unified `data/audit.log` format and verified dual `data/KILL` switch enforcement.

## [0.1.0] - 2026-12-01
### Added
- Initial architecture, mock MCP server (`src/mock_server.py`), audit logging, and Baileys WhatsApp bridge.
- Local audio transcription support (`src/transcribe.py` via `faster-whisper`).
- CLI client (`bin/ahmed-chat.py`).
