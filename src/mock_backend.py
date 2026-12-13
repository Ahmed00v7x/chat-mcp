"""In-memory mock backend with fixture chats. No network, no accounts."""

CHATS = [
    {"chat_id": "mock-wa-1", "platform": "whatsapp", "name": "Mock Study Group", "unread": 2},
    {"chat_id": "mock-tg-1", "platform": "telegram", "name": "Mock Channel", "unread": 0},
]

MESSAGES = [
    {"id": "m1", "chat_id": "mock-wa-1", "sender": "Sara", "type": "text",
     "text": "امتحان الكمبيوتر يوم الأحد", "ts": 1764800000},
    {"id": "m2", "chat_id": "mock-wa-1", "sender": "Omar", "type": "document",
     "text": "Final 2 Question bank.pdf", "ts": 1764800100},
    {"id": "m3", "chat_id": "mock-wa-1", "sender": "Sara", "type": "voice",
     "text": "", "ts": 1764800200, "duration_s": 12},
    {"id": "m4", "chat_id": "mock-tg-1", "sender": "Admin", "type": "text",
     "text": "Welcome to the mock channel", "ts": 1764800300},
]


def list_chats(platform=None, limit=20):
    rows = [c for c in CHATS if platform is None or c["platform"] == platform]
    return rows[:limit]


def read_messages(chat_id, limit=20):
    rows = [m for m in MESSAGES if m["chat_id"] == chat_id]
    return rows[-limit:]


def search_messages(query, platform=None):
    q = query.lower()
    out = []
    for m in MESSAGES:
        chat = next(c for c in CHATS if c["chat_id"] == m["chat_id"])
        if platform and chat["platform"] != platform:
            continue
        if q in m["text"].lower():
            out.append(m)
    return out


def get_message(message_id):
    for m in MESSAGES:
        if m["id"] == message_id:
            return m
    return None
