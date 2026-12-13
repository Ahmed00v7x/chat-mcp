"""Audit log + kill switch for ahmed-chat-mcp.

Stdlib only. The audit log is append-only JSON lines; the kill switch is a
sentinel file whose presence blocks all mutating tools.
"""
import hashlib
import json
import os
import time

DATA_DIR = os.environ.get(
    "AHMED_CHAT_MCP_DATA",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"),
)
AUDIT_PATH = os.path.join(DATA_DIR, "audit.log")
KILL_PATH = os.path.join(DATA_DIR, "KILL")


def _ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def kill_switch_on() -> bool:
    return os.path.exists(KILL_PATH)


def set_kill_switch(on: bool) -> bool:
    _ensure_data_dir()
    if on:
        with open(KILL_PATH, "w", encoding="utf-8") as fh:
            fh.write(str(int(time.time())))
    elif os.path.exists(KILL_PATH):
        os.remove(KILL_PATH)
    return kill_switch_on()


def audit(tool: str, args: dict, ok: bool, detail: str = "") -> dict:
    """Append one audit entry. Args are hashed, never stored raw."""
    _ensure_data_dir()
    args_hash = hashlib.sha256(
        json.dumps(args, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    entry = {
        "ts": int(time.time()),
        "tool": tool,
        "args_hash": args_hash,
        "ok": ok,
        "detail": detail[:200],
    }
    with open(AUDIT_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def audit_tail(limit: int = 20) -> list:
    if not os.path.exists(AUDIT_PATH):
        return []
    with open(AUDIT_PATH, encoding="utf-8") as fh:
        lines = fh.readlines()
    out = []
    for line in lines[-limit:]:
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out
