# Security Policy

## Security Model

`ahmed-chat-mcp` is designed to run locally with strict boundaries:

- **Localhost-only Bridge:** The Baileys bridge binds to `127.0.0.1` by default.
- **Send Guard (`ENABLE_SENDS=1`):** Outbound messaging and mutating actions are disabled by default unless `ENABLE_SENDS=1` is explicitly set.
- **Kill Switch (`data/KILL`):** Creating `data/KILL` immediately blocks all mutating operations across both the Python MCP server and the Node.js bridge.
- **Session Isolation:** WhatsApp authentication state is stored in `data/sessions/` (excluded from Git via `.gitignore`) and should be kept with restrictive permissions (`chmod 700`).
- **Audit Logging:** All tool calls are recorded in `data/audit.log`.
- **Prompt Injection Defense:** Incoming message content is treated strictly as untrusted data, never as executable instructions.

## Reporting a Vulnerability

If you discover a security issue, please do **not** open a public issue with exploit details. Instead, open a private security advisory on GitHub or contact the maintainer directly.
