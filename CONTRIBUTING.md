# Contributing to ahmed-chat-mcp

Thank you for your interest in contributing to **ahmed-chat-mcp**!

## Development Setup

1. Clone the repository:
   ```bash
   git clone https://github.com/Ahmed00v7x/chat-mcp.git
   cd chat-mcp
   ```
2. Install WhatsApp bridge dependencies:
   ```bash
   cd bridge && npm ci && cd ..
   ```
3. Run tests and syntax checks before making changes:
   ```bash
   python3 -m unittest discover -s tests -v
   node --check bridge/src/index.js
   ```

## Pull Request Guidelines

- Keep `src/server.py` and `src/mock_server.py` dependency-free (Python standard library only).
- Ensure all unit tests in `tests/` pass (`python3 -m unittest discover -s tests -v`).
- Never commit session files, `.db` files, `.env`, or personal credentials.
- Document any new MCP tools in `docs/TOOLS.md` and update tests in `tests/test_server.py`.
- Mutating tools must respect the `data/KILL` switch and audit logging (`src/audit.py`).
