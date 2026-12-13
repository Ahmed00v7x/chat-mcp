'use strict';

/*
 * Ahmed Chat MCP — WhatsApp bridge (Baileys 6.7.24, localhost only).
 *
 * HTTP API on 127.0.0.1:8787 (or WA_BRIDGE_PORT) proxied by src/server.py.
 * Every mutating endpoint respects the kill switch (data/KILL). Endpoints
 * that transmit a message/receipt/presence also require ENABLE_SENDS=1.
 * No auto-reply / auto-send: inbound message content is data, never
 * instructions. Sessions are secrets (data/sessions, mode 700).
 *
 * API names used here were verified against @whiskeysockets/baileys
 * 6.7.24 (lib/Socket/{chats,groups,messages-send,messages-recv,
 * newsletter,socket}.js). Anything Baileys 6.7.24 does not expose
 * (poll voting, listing channels, listing statuses, initiating calls)
 * is answered with { ok:false, error:'not_supported' } — never faked.
 */

const http = require('http');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const QRCode = require('qrcode');
const { DatabaseSync } = require('node:sqlite');
const { HttpsProxyAgent } = require('https-proxy-agent');
const baileys = require('@whiskeysockets/baileys');

const makeWASocket = baileys.default;
const {
  useMultiFileAuthState,
  DisconnectReason,
  downloadMediaMessage,
  fetchLatestBaileysVersion,
} = baileys;

const ROOT = path.resolve(__dirname, '..', '..');
const DATA_DIR = path.join(ROOT, 'data');
const SESSION_DIR = path.join(DATA_DIR, 'sessions', 'whatsapp');
const MEDIA_DIR = path.join(DATA_DIR, 'media');
const AUDIT_LOG = path.join(DATA_DIR, 'audit.log');
const DB_PATH = path.join(DATA_DIR, 'chat.db');
const KILL_FILE = path.join(DATA_DIR, 'KILL');
const HOST = '127.0.0.1';
const PORT = Number(process.env.WA_BRIDGE_PORT || 8787);
const SENDS_ENABLED = process.env.ENABLE_SENDS === '1';
const MAX_MESSAGES_PER_CHAT = Math.max(
  100, Number(process.env.WA_MAX_MESSAGES_PER_CHAT || 5000) || 5000
);

fs.mkdirSync(SESSION_DIR, { recursive: true, mode: 0o700 });
fs.mkdirSync(MEDIA_DIR, { recursive: true, mode: 0o700 });

let sock = null;
let connectionState = 'starting';
let currentQr = null;
let lastError = null;
const chats = new Map();
const messagesByChat = new Map();
const rawMessages = new Map();
const contacts = new Map(); // jid -> { id, name, updatedAt }
const callEvents = []; // most recent first, max 100

const db = new DatabaseSync(DB_PATH);
db.exec(`
  CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    name TEXT,
    unread_count INTEGER DEFAULT 0,
    last_message_at TEXT,
    updated_at TEXT
  );
  CREATE TABLE IF NOT EXISTS messages (
    chat_id TEXT NOT NULL,
    id TEXT NOT NULL,
    from_me INTEGER DEFAULT 0,
    participant TEXT,
    sender TEXT,
    ts TEXT,
    kind TEXT,
    text TEXT,
    media_json TEXT,
    raw_json TEXT,
    PRIMARY KEY (chat_id, id)
  );
  CREATE TABLE IF NOT EXISTS media (
    chat_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    path TEXT,
    bytes INTEGER,
    kind TEXT,
    downloaded_at TEXT,
    PRIMARY KEY (chat_id, message_id)
  );
  CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,
    name TEXT,
    updated_at TEXT
  );
`);
const upsertChatStmt = db.prepare(`
  INSERT INTO chats (id, name, unread_count, last_message_at, updated_at)
  VALUES (?, ?, ?, ?, ?)
  ON CONFLICT(id) DO UPDATE SET
    name = excluded.name,
    unread_count = excluded.unread_count,
    last_message_at = excluded.last_message_at,
    updated_at = excluded.updated_at
`);
const upsertMessageStmt = db.prepare(`
  INSERT INTO messages (chat_id, id, from_me, participant, sender, ts, kind, text, media_json, raw_json)
  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
  ON CONFLICT(chat_id, id) DO UPDATE SET
    from_me = excluded.from_me,
    participant = excluded.participant,
    sender = excluded.sender,
    ts = excluded.ts,
    kind = excluded.kind,
    text = excluded.text,
    media_json = excluded.media_json,
    raw_json = excluded.raw_json
`);
const upsertMediaStmt = db.prepare(`
  INSERT INTO media (chat_id, message_id, path, bytes, kind, downloaded_at)
  VALUES (?, ?, ?, ?, ?, ?)
  ON CONFLICT(chat_id, message_id) DO UPDATE SET
    path = excluded.path,
    bytes = excluded.bytes,
    kind = excluded.kind,
    downloaded_at = excluded.downloaded_at
`);
const upsertContactStmt = db.prepare(`
  INSERT INTO contacts (id, name, updated_at)
  VALUES (?, ?, ?)
  ON CONFLICT(id) DO UPDATE SET
    name = excluded.name,
    updated_at = excluded.updated_at
`);

function serializeRaw(value) {
  return JSON.stringify(value, (_key, val) => {
    if (Buffer.isBuffer(val) || val instanceof Uint8Array) {
      return { __buf: Buffer.from(val).toString('base64') };
    }
    if (val && typeof val === 'object' && val.type === 'Buffer' && Array.isArray(val.data)) {
      return { __buf: Buffer.from(val.data).toString('base64') };
    }
    if (val && typeof val === 'object' && 'low' in val && 'high' in val && 'unsigned' in val) {
      return Number(val);
    }
    return val;
  });
}

function reviveRaw(json) {
  if (!json) return null;
  return JSON.parse(json, (_key, val) => {
    if (val && typeof val === 'object' && typeof val.__buf === 'string') {
      return Buffer.from(val.__buf, 'base64');
    }
    return val;
  });
}

function loadPersisted() {
  for (const row of db.prepare('SELECT * FROM chats').all()) {
    chats.set(row.id, {
      id: row.id,
      name: row.name,
      unreadCount: row.unread_count || 0,
      lastMessageAt: row.last_message_at || null,
    });
  }
  for (const row of db.prepare('SELECT * FROM contacts').all()) {
    contacts.set(row.id, { id: row.id, name: row.name, updatedAt: row.updated_at });
  }
  const rows = db.prepare('SELECT * FROM messages ORDER BY COALESCE(ts, \'\') ASC').all();
  for (const row of rows) {
    const msg = {
      id: row.id,
      chatId: row.chat_id,
      fromMe: Boolean(row.from_me),
      participant: row.participant,
      sender: row.sender,
      timestamp: row.ts,
      kind: row.kind,
      text: row.text || '',
      media: row.media_json ? JSON.parse(row.media_json) : null,
    };
    const list = messagesByChat.get(row.chat_id) || [];
    list.push(msg);
    messagesByChat.set(row.chat_id, list.slice(-MAX_MESSAGES_PER_CHAT));
    const raw = reviveRaw(row.raw_json);
    if (raw) rawMessages.set(`${row.chat_id}:${row.id}`, raw);
    if (!chats.has(row.chat_id)) chats.set(row.chat_id, { id: row.chat_id, name: null, unreadCount: 0 });
  }
}
loadPersisted();

function audit(action, detail = {}) {
  const entry = {
    ts: new Date().toISOString(),
    platform: 'whatsapp',
    action,
    detail,
  };
  fs.appendFileSync(AUDIT_LOG, JSON.stringify(entry) + '\n', { mode: 0o600 });
}

function killSwitchOn() {
  return fs.existsSync(KILL_FILE);
}

function jidUser(jid) {
  return typeof jid === 'string' ? jid.split('@')[0].split(':')[0] : null;
}

/** Accept a bare phone number ("2010...") or a full JID; return a JID. */
function normalizeJid(input, group = false) {
  if (!input || typeof input !== 'string') return null;
  const s = input.trim();
  if (s.includes('@')) return s;
  const digits = s.replace(/\D/g, '');
  if (!digits) return null;
  return `${digits}@${group ? 'g.us' : 's.whatsapp.net'}`;
}

function isGroupJid(jid) {
  return typeof jid === 'string' && jid.endsWith('@g.us');
}

function messageText(message) {
  if (!message) return '';
  return (
    message.conversation ||
    message.extendedTextMessage?.text ||
    message.imageMessage?.caption ||
    message.videoMessage?.caption ||
    message.documentMessage?.caption ||
    message.buttonsResponseMessage?.selectedDisplayText ||
    message.listResponseMessage?.title ||
    message.pollCreationMessage?.name ||
    message.pollCreationMessageV2?.name ||
    message.pollCreationMessageV3?.name ||
    ''
  );
}

function messageKind(message) {
  if (!message) return 'unknown';
  if (message.conversation || message.extendedTextMessage) return 'text';
  if (message.imageMessage) return 'image';
  if (message.videoMessage) return 'video';
  if (message.audioMessage) return message.audioMessage.ptt ? 'voice' : 'audio';
  if (message.documentMessage) return 'document';
  if (message.stickerMessage) return 'sticker';
  if (message.contactMessage || message.contactsArrayMessage) return 'contact';
  if (message.locationMessage || message.liveLocationMessage) return 'location';
  if (message.pollCreationMessage || message.pollCreationMessageV2 || message.pollCreationMessageV3) return 'poll';
  if (message.reactionMessage) return 'reaction';
  return Object.keys(message)[0] || 'unknown';
}

function mediaMeta(message) {
  const media =
    message?.imageMessage ||
    message?.videoMessage ||
    message?.audioMessage ||
    message?.documentMessage ||
    message?.stickerMessage;
  if (!media) return null;
  return {
    mimetype: media.mimetype || null,
    fileName: media.fileName || null,
    fileLength: media.fileLength ? Number(media.fileLength) : null,
    seconds: media.seconds || null,
    caption: media.caption || null,
  };
}

function normalizeMessage(msg) {
  const chatId = msg.key?.remoteJid;
  const id = msg.key?.id;
  if (!chatId || !id) return null;
  const ts = Number(msg.messageTimestamp || 0);
  return {
    id,
    chatId,
    fromMe: Boolean(msg.key?.fromMe),
    participant: msg.key?.participant || null,
    sender: msg.key?.fromMe ? 'me' : (msg.key?.participant || chatId),
    timestamp: ts ? new Date(ts * 1000).toISOString() : null,
    kind: messageKind(msg.message),
    text: messageText(msg.message),
    media: mediaMeta(msg.message),
  };
}

function storeContact(jid, name) {
  if (!jid || !name) return;
  const now = new Date().toISOString();
  contacts.set(jid, { id: jid, name, updatedAt: now });
  try { upsertContactStmt.run(jid, name, now); } catch { /* best effort */ }
}

function storeMessage(msg) {
  const normalized = normalizeMessage(msg);
  if (!normalized) return;
  rawMessages.set(`${normalized.chatId}:${normalized.id}`, msg);
  const list = messagesByChat.get(normalized.chatId) || [];
  const existing = list.findIndex((m) => m.id === normalized.id);
  if (existing >= 0) list[existing] = normalized;
  else list.push(normalized);
  list.sort((a, b) => String(a.timestamp || '').localeCompare(String(b.timestamp || '')));
  messagesByChat.set(normalized.chatId, list.slice(-MAX_MESSAGES_PER_CHAT));
  if (!chats.has(normalized.chatId)) {
    chats.set(normalized.chatId, { id: normalized.chatId, name: null, unreadCount: 0 });
  }
  // Track display names for contact search.
  if (msg.pushName) {
    const senderJid = normalized.fromMe
      ? (sock?.user?.id || null)
      : (normalized.participant || normalized.chatId);
    if (senderJid && !isGroupJid(senderJid)) storeContact(senderJid, msg.pushName);
  }
  upsertMessageStmt.run(
    normalized.chatId,
    normalized.id,
    normalized.fromMe ? 1 : 0,
    normalized.participant,
    normalized.sender,
    normalized.timestamp,
    normalized.kind,
    normalized.text,
    normalized.media ? JSON.stringify(normalized.media) : null,
    serializeRaw(msg),
  );
}

function storeChat(chat) {
  if (!chat?.id) return;
  const prev = chats.get(chat.id) || {};
  const next = {
    ...prev,
    id: chat.id,
    name: chat.name || chat.subject || prev.name || null,
    unreadCount: chat.unreadCount ?? prev.unreadCount ?? 0,
    lastMessageAt: chat.conversationTimestamp
      ? new Date(Number(chat.conversationTimestamp) * 1000).toISOString()
      : prev.lastMessageAt || null,
  };
  chats.set(chat.id, next);
  if (!isGroupJid(chat.id) && next.name) storeContact(chat.id, next.name);
  upsertChatStmt.run(next.id, next.name, next.unreadCount || 0, next.lastMessageAt, new Date().toISOString());
}

function sortedMessages(chatId) {
  const list = messagesByChat.get(chatId) || [];
  return [...list].sort((a, b) => String(a.timestamp || '').localeCompare(String(b.timestamp || '')));
}

/** Paginate stored messages newest-first. `before` is an ISO timestamp or a message id. */
function paginateMessages(chatId, limit, before) {
  const asc = sortedMessages(chatId);
  let pool = asc;
  if (before) {
    const byId = asc.findIndex((m) => m.id === before);
    if (byId >= 0) pool = asc.slice(0, byId);
    else pool = asc.filter((m) => String(m.timestamp || '') < String(before));
  }
  const page = pool.slice(-Math.max(1, limit)).reverse();
  return {
    messages: page,
    nextBefore: page.length ? page[page.length - 1].timestamp || page[page.length - 1].id : null,
    hasMore: pool.length > page.length,
    totalKnown: asc.length,
  };
}

function messageKeyFor(chatId, messageId) {
  const stored = (messagesByChat.get(chatId) || []).find((m) => m.id === messageId);
  const key = { remoteJid: chatId, id: messageId, fromMe: Boolean(stored?.fromMe) };
  if (stored?.participant) key.participant = stored.participant;
  return { key, stored };
}

async function startSocket() {
  const { state, saveCreds } = await useMultiFileAuthState(SESSION_DIR);
  const { version } = await fetchLatestBaileysVersion();

  const proxyUrl =
    process.env.HTTPS_PROXY ||
    process.env.https_proxy ||
    process.env.HTTP_PROXY ||
    process.env.http_proxy ||
    process.env.ALL_PROXY ||
    process.env.all_proxy;
  const agent = proxyUrl ? new HttpsProxyAgent(proxyUrl) : undefined;

  sock = makeWASocket({
    auth: state,
    version,
    agent,
    printQRInTerminal: false,
    browser: baileys.Browsers?.ubuntu ? baileys.Browsers.ubuntu('Chrome') : ['Ubuntu', 'Chrome', '20.0.04'],
    syncFullHistory: true,
    markOnlineOnConnect: false,
  });

  sock.ev.on('creds.update', saveCreds);

  sock.ev.on('connection.update', async (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      currentQr = qr;
      connectionState = 'waiting_for_link';
      audit('qr_available', {});
    }
    if (connection === 'open') {
      connectionState = 'open';
      currentQr = null;
      lastError = null;
      audit('connection_open', {});
    }
    if (connection === 'close') {
      const statusCode = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = statusCode === DisconnectReason.loggedOut;
      connectionState = loggedOut ? 'logged_out' : 'closed';
      lastError = loggedOut ? 'logged_out' : 'connection_closed';
      audit('connection_close', { loggedOut: Boolean(loggedOut) });
      if (!loggedOut) {
        setTimeout(() => startSocket().catch((err) => {
          lastError = String(err?.message || err);
          audit('reconnect_failed', {});
        }), 3000);
      }
    }
  });

  sock.ev.on('messaging-history.set', ({ chats: historyChats, messages }) => {
    (historyChats || []).forEach(storeChat);
    (messages || []).forEach(storeMessage);
    audit('history_set', { chats: (historyChats || []).length, messages: (messages || []).length });
  });

  sock.ev.on('chats.upsert', (items) => (items || []).forEach(storeChat));
  sock.ev.on('chats.update', (items) => (items || []).forEach(storeChat));
  sock.ev.on('messages.upsert', ({ messages }) => (messages || []).forEach(storeMessage));
  sock.ev.on('contacts.update', (items) => {
    (items || []).forEach((c) => {
      if (c?.id && (c.notify || c.name)) storeContact(c.id, c.notify || c.name);
    });
  });

  // Call events are logged only — Baileys 6.7.24 has no API to initiate calls.
  sock.ev.on('call', (calls) => {
    (calls || []).forEach((call) => {
      const entry = {
        id: call.id || null,
        from: call.from || null,
        chatId: call.chatId || null,
        isVideo: Boolean(call.isVideo),
        isGroup: Boolean(call.isGroup),
        status: call.status || null,
        date: call.date ? new Date(Number(call.date) * 1000).toISOString() : null,
      };
      callEvents.unshift(entry);
      if (callEvents.length > 100) callEvents.length = 100;
      audit('call_event', { status: entry.status, isVideo: entry.isVideo, isGroup: entry.isGroup });
    });
  });
}

function sendJson(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(payload),
  });
  res.end(payload);
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    let data = '';
    req.on('data', (chunk) => {
      data += chunk;
      if (data.length > 1024 * 1024) reject(new Error('body_too_large'));
    });
    req.on('end', () => {
      if (!data) return resolve({});
      try { resolve(JSON.parse(data)); } catch (err) { reject(err); }
    });
    req.on('error', reject);
  });
}

function extensionForMime(mimetype, fileName) {
  if (fileName && path.extname(fileName)) return path.extname(fileName);
  const map = {
    'image/jpeg': '.jpg',
    'image/png': '.png',
    'image/webp': '.webp',
    'video/mp4': '.mp4',
    'audio/ogg': '.ogg',
    'audio/mpeg': '.mp3',
    'application/pdf': '.pdf',
  };
  return map[mimetype] || '.bin';
}

/** Kill switch blocks every mutating endpoint. Returns true when blocked. */
function blockedByKillSwitch(res) {
  if (killSwitchOn()) {
    sendJson(res, 403, { ok: false, error: 'kill_switch_on' });
    return true;
  }
  return false;
}

/** Message-transmitting endpoints additionally require ENABLE_SENDS=1. */
function blockedBySendsGate(res) {
  if (!SENDS_ENABLED) {
    sendJson(res, 403, { ok: false, error: 'sends_disabled_until_verified' });
    return true;
  }
  return false;
}

function requireSock(res) {
  if (!sock || connectionState !== 'open') {
    sendJson(res, 503, { ok: false, error: 'socket_not_ready', connection: connectionState });
    return false;
  }
  return true;
}

function notSupported(res, detail) {
  // HTTP 200 with ok:false so the Python proxy passes the detail through.
  return sendJson(res, 200, { ok: false, error: 'not_supported', detail });
}

async function handle(req, res) {
  const url = new URL(req.url, `http://${HOST}:${PORT}`);

  if (req.method === 'GET' && url.pathname === '/status') {
    return sendJson(res, 200, {
      platform: 'whatsapp',
      connection: connectionState,
      registered: Boolean(sock?.authState?.creds?.registered),
      ready: connectionState === 'open',
      qrAvailable: Boolean(currentQr),
      sendsEnabled: SENDS_ENABLED,
      killSwitch: killSwitchOn(),
      maxMessagesPerChat: MAX_MESSAGES_PER_CHAT,
      chatsKnown: chats.size,
      contactsKnown: contacts.size,
      messagesKnown: [...messagesByChat.values()].reduce((sum, list) => sum + list.length, 0),
      callsSeen: callEvents.length,
      lastError,
    });
  }

  if (req.method === 'GET' && url.pathname === '/qr.png') {
    if (!currentQr) return sendJson(res, 404, { error: 'qr_not_available' });
    const png = await QRCode.toBuffer(currentQr, { type: 'png', width: 1024, margin: 4 });
    res.writeHead(200, { 'Content-Type': 'image/png', 'Content-Length': png.length });
    return res.end(png);
  }

  if (req.method === 'POST' && url.pathname === '/pairing-code') {
    if (blockedByKillSwitch(res)) return;
    const body = await readJson(req);
    const phone = String(body.phone || process.env.AHMED_WA_PHONE || '').replace(/\D/g, '');
    if (!phone) return sendJson(res, 400, { error: 'phone_required' });
    if (!sock) return sendJson(res, 503, { error: 'socket_not_ready' });
    if (sock.authState?.creds?.registered) return sendJson(res, 409, { error: 'already_registered' });
    if (typeof sock.requestPairingCode !== 'function') {
      return sendJson(res, 501, { error: 'pairing_code_not_supported' });
    }
    const code = await sock.requestPairingCode(phone);
    audit('pairing_code_requested', {});
    return sendJson(res, 200, { code });
  }

  // ---------- Read: chats ----------
  if (req.method === 'GET' && url.pathname === '/chats') {
    const limit = Math.min(Number(url.searchParams.get('limit') || 50), 200);
    const items = [...chats.values()]
      .sort((a, b) => String(b.lastMessageAt || '').localeCompare(String(a.lastMessageAt || '')))
      .slice(0, limit);
    return sendJson(res, 200, { chats: items });
  }

  if (req.method === 'GET' && url.pathname === '/chat') {
    const rawChatId = url.searchParams.get('chatId');
    const chatId = rawChatId && rawChatId.includes('@') ? rawChatId : normalizeJid(rawChatId || '');
    if (!chatId) return sendJson(res, 400, { error: 'chatId_required' });
    const chat = chats.get(chatId) || { id: chatId, name: null, unreadCount: 0, lastMessageAt: null };
    let participants = null;
    let metadata = null;
    if (isGroupJid(chatId) && sock && typeof sock.groupMetadata === 'function') {
      try {
        metadata = await sock.groupMetadata(chatId);
        participants = (metadata.participants || []).map((p) => ({
          id: p.id, admin: p.admin || null, isSuperAdmin: Boolean(p.isSuperAdmin),
        }));
      } catch (err) {
        metadata = { error: String(err?.message || err) };
      }
    } else if (!isGroupJid(chatId)) {
      participants = [{ id: chatId, admin: null }];
    }
    return sendJson(res, 200, {
      chat: {
        ...chat,
        isGroup: isGroupJid(chatId),
        subject: metadata?.subject || chat.name || null,
        description: metadata?.desc || null,
        owner: metadata?.owner || null,
        creation: metadata?.creation ? new Date(Number(metadata.creation) * 1000).toISOString() : null,
        participants,
      },
    });
  }

  if (req.method === 'GET' && url.pathname === '/contacts/search') {
    const q = String(url.searchParams.get('q') || '').trim().toLowerCase();
    const limit = Math.min(Number(url.searchParams.get('limit') || 50), 200);
    if (!q) return sendJson(res, 400, { error: 'q_required' });
    const results = [...contacts.values()]
      .filter((c) => (c.name || '').toLowerCase().includes(q) || (c.id || '').toLowerCase().includes(q))
      .slice(0, limit);
    // If the query looks like a phone number, verify it on WhatsApp too.
    let onWhatsApp = null;
    if (/^\+?\d{7,15}$/.test(q) && sock && typeof sock.onWhatsApp === 'function') {
      try {
        const jid = normalizeJid(q);
        onWhatsApp = await sock.onWhatsApp(jid);
      } catch { onWhatsApp = null; }
    }
    return sendJson(res, 200, { contacts: results, onWhatsApp });
  }

  // ---------- Read: messages ----------
  if (req.method === 'GET' && url.pathname === '/messages') {
    const chatId = url.searchParams.get('chatId');
    const limit = Math.min(Number(url.searchParams.get('limit') || 50), 500);
    const before = url.searchParams.get('before') || null;
    if (!chatId) return sendJson(res, 400, { error: 'chatId_required' });
    return sendJson(res, 200, paginateMessages(chatId, limit, before));
  }

  if (req.method === 'GET' && url.pathname === '/search') {
    const q = String(url.searchParams.get('q') || '').toLowerCase();
    const chatId = url.searchParams.get('chatId') || null;
    const kind = url.searchParams.get('kind') || null;
    const fromMe = url.searchParams.get('fromMe');
    const from = url.searchParams.get('from') || null; // ISO date
    const to = url.searchParams.get('to') || null; // ISO date
    const mediaOnly = url.searchParams.get('mediaOnly') === 'true';
    const limit = Math.min(Number(url.searchParams.get('limit') || 200), 500);
    const hasFilter = q || kind || fromMe !== null || from || to || mediaOnly || chatId;
    if (!hasFilter) return sendJson(res, 400, { error: 'q_or_filter_required' });
    const pools = chatId ? [[chatId, messagesByChat.get(chatId) || []]] : [...messagesByChat.entries()];
    const results = [];
    for (const [, list] of pools) {
      for (const msg of list) {
        if (q && !(msg.text || '').toLowerCase().includes(q)) continue;
        if (kind && msg.kind !== kind) continue;
        if (fromMe !== null && msg.fromMe !== (fromMe === 'true')) continue;
        if (from && String(msg.timestamp || '') < from) continue;
        if (to && String(msg.timestamp || '') > to) continue;
        if (mediaOnly && !msg.media) continue;
        results.push(msg);
      }
    }
    results.sort((a, b) => String(b.timestamp || '').localeCompare(String(a.timestamp || '')));
    return sendJson(res, 200, { results: results.slice(0, limit), total: results.length });
  }

  // ---------- Media ----------
  if (req.method === 'GET' && url.pathname === '/media/describe') {
    const chatId = url.searchParams.get('chatId');
    const messageId = url.searchParams.get('messageId');
    if (!chatId || !messageId) return sendJson(res, 400, { error: 'chatId_and_messageId_required' });
    const raw = rawMessages.get(`${chatId}:${messageId}`);
    if (!raw) return sendJson(res, 404, { error: 'message_not_in_memory' });
    const normalized = normalizeMessage(raw);
    if (!normalized?.media) return sendJson(res, 200, { ok: true, hasMedia: false, kind: normalized?.kind || 'unknown' });
    return sendJson(res, 200, {
      ok: true, hasMedia: true, kind: normalized.kind,
      mimetype: normalized.media.mimetype,
      fileName: normalized.media.fileName,
      bytes: normalized.media.fileLength,
      seconds: normalized.media.seconds,
      caption: normalized.media.caption,
    });
  }

  if (req.method === 'POST' && url.pathname === '/media/download') {
    const body = await readJson(req);
    const key = `${body.chatId}:${body.messageId}`;
    const raw = rawMessages.get(key);
    if (!raw) return sendJson(res, 404, { error: 'message_not_in_memory' });
    const normalized = normalizeMessage(raw);
    if (!normalized?.media) return sendJson(res, 400, { error: 'message_has_no_media' });
    const buffer = await downloadMediaMessage(raw, 'buffer', {}, {
      logger: console,
      reuploadRequest: sock.updateMediaMessage,
    });
    const hash = crypto.createHash('sha256').update(buffer).digest('hex').slice(0, 16);
    const ext = extensionForMime(normalized.media.mimetype, normalized.media.fileName);
    const filePath = path.join(MEDIA_DIR, `${hash}${ext}`);
    fs.writeFileSync(filePath, buffer, { mode: 0o600 });
    upsertMediaStmt.run(body.chatId, body.messageId, filePath, buffer.length, normalized.kind, new Date().toISOString());
    audit('media_downloaded', { kind: normalized.kind, bytes: buffer.length });
    return sendJson(res, 200, {
      path: filePath,
      bytes: buffer.length,
      kind: normalized.kind,
      media: normalized.media,
    });
  }

  // ---------- Send: text / file / location / contact / sticker ----------
  if (req.method === 'POST' && url.pathname === '/send/text') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.text) return sendJson(res, 400, { error: 'chatId_and_text_required' });
    const sent = await sock.sendMessage(body.chatId, { text: String(body.text) });
    audit('send_text', { chat: jidUser(body.chatId) ? 'known' : 'unknown' });
    return sendJson(res, 200, { id: sent?.key?.id || null });
  }

  if (req.method === 'POST' && url.pathname === '/send/file') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.path) return sendJson(res, 400, { error: 'chatId_and_path_required' });
    const filePath = path.resolve(String(body.path));
    const buffer = fs.readFileSync(filePath);
    const kind = body.kind || 'document';
    let content;
    if (kind === 'image') content = { image: buffer, caption: body.caption || '' };
    else if (kind === 'video') content = { video: buffer, caption: body.caption || '' };
    else if (kind === 'voice') content = { audio: buffer, mimetype: 'audio/ogg; codecs=opus', ptt: true };
    else content = { document: buffer, fileName: path.basename(filePath), caption: body.caption || '' };
    const sent = await sock.sendMessage(body.chatId, content);
    audit('send_file', { kind, bytes: buffer.length });
    return sendJson(res, 200, { id: sent?.key?.id || null });
  }

  if (req.method === 'POST' && url.pathname === '/send/location') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || body.latitude === undefined || body.longitude === undefined) {
      return sendJson(res, 400, { error: 'chatId_latitude_longitude_required' });
    }
    const sent = await sock.sendMessage(body.chatId, {
      location: {
        degreesLatitude: Number(body.latitude),
        degreesLongitude: Number(body.longitude),
        name: body.name || undefined,
        address: body.address || undefined,
      },
    });
    audit('send_location', {});
    return sendJson(res, 200, { id: sent?.key?.id || null });
  }

  if (req.method === 'POST' && url.pathname === '/send/contact') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId) return sendJson(res, 400, { error: 'chatId_required' });
    let vcard = body.vcard || null;
    if (!vcard && body.phone) {
      const digits = String(body.phone).replace(/\D/g, '');
      const name = body.displayName || digits;
      vcard = `BEGIN:VCARD\nVERSION:3.0\nN:${name};;;;\nFN:${name}\nTEL;TYPE=CELL:+${digits}\nEND:VCARD`;
    }
    if (!vcard) return sendJson(res, 400, { error: 'vcard_or_phone_required' });
    const sent = await sock.sendMessage(body.chatId, {
      contacts: { displayName: body.displayName || 'Contact', contacts: [{ vcard }] },
    });
    audit('send_contact', {});
    return sendJson(res, 200, { id: sent?.key?.id || null });
  }

  if (req.method === 'POST' && url.pathname === '/send/sticker') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.path) return sendJson(res, 400, { error: 'chatId_and_path_required' });
    const filePath = path.resolve(String(body.path));
    if (path.extname(filePath).toLowerCase() !== '.webp') {
      return sendJson(res, 400, {
        ok: false, error: 'sticker_must_be_webp',
        detail: 'This project does not convert images to WebP. Send a .webp file (e.g. convert with ffmpeg/cwebp first).',
      });
    }
    const buffer = fs.readFileSync(filePath);
    const sent = await sock.sendMessage(body.chatId, { sticker: buffer });
    audit('send_sticker', { bytes: buffer.length });
    return sendJson(res, 200, { id: sent?.key?.id || null });
  }

  // ---------- Groups ----------
  if (req.method === 'POST' && url.pathname === '/group/create') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.subject || !Array.isArray(body.participants) || !body.participants.length) {
      return sendJson(res, 400, { error: 'subject_and_participants_required' });
    }
    const participants = body.participants.map((p) => normalizeJid(p)).filter(Boolean);
    const meta = await sock.groupCreate(String(body.subject), participants);
    audit('group_create', { subject: String(body.subject) });
    return sendJson(res, 200, { ok: true, group: meta });
  }

  if (req.method === 'GET' && url.pathname === '/group') {
    const chatId = url.searchParams.get('chatId');
    if (!chatId) return sendJson(res, 400, { error: 'chatId_required' });
    if (!requireSock(res)) return;
    const meta = await sock.groupMetadata(chatId);
    return sendJson(res, 200, { ok: true, group: meta });
  }

  if (req.method === 'POST' && url.pathname === '/group/participants') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    const action = body.action; // add | remove | promote | demote
    if (!body.chatId || !Array.isArray(body.participants) || !body.participants.length ||
        !['add', 'remove', 'promote', 'demote'].includes(action)) {
      return sendJson(res, 400, { error: 'chatId_participants_and_valid_action_required' });
    }
    const participants = body.participants.map((p) => normalizeJid(p)).filter(Boolean);
    const result = await sock.groupParticipantsUpdate(body.chatId, participants, action);
    audit('group_participants_update', { action });
    return sendJson(res, 200, { ok: true, result });
  }

  if (req.method === 'POST' && url.pathname === '/group/subject') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.subject) return sendJson(res, 400, { error: 'chatId_and_subject_required' });
    await sock.groupUpdateSubject(body.chatId, String(body.subject));
    audit('group_update_subject', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'POST' && url.pathname === '/group/description') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || body.description === undefined) return sendJson(res, 400, { error: 'chatId_and_description_required' });
    await sock.groupUpdateDescription(body.chatId, String(body.description));
    audit('group_update_description', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'POST' && url.pathname === '/group/picture') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.path) return sendJson(res, 400, { error: 'chatId_and_path_required' });
    const buffer = fs.readFileSync(path.resolve(String(body.path)));
    // Baileys 6.7.24 has no groupUpdatePicture; updateProfilePicture(jid, buffer)
    // targets any JID, including a group.
    await sock.updateProfilePicture(body.chatId, buffer);
    audit('group_update_picture', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'POST' && url.pathname === '/group/leave') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId) return sendJson(res, 400, { error: 'chatId_required' });
    await sock.groupLeave(body.chatId);
    audit('group_leave', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'GET' && url.pathname === '/group/invite') {
    const chatId = url.searchParams.get('chatId');
    if (!chatId) return sendJson(res, 400, { error: 'chatId_required' });
    if (!requireSock(res)) return;
    const code = await sock.groupInviteCode(chatId);
    return sendJson(res, 200, { ok: true, code, link: code ? `https://chat.whatsapp.com/${code}` : null });
  }

  if (req.method === 'POST' && url.pathname === '/group/revoke-invite') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId) return sendJson(res, 400, { error: 'chatId_required' });
    const code = await sock.groupRevokeInvite(body.chatId);
    audit('group_revoke_invite', {});
    return sendJson(res, 200, { ok: true, code, link: code ? `https://chat.whatsapp.com/${code}` : null });
  }

  if (req.method === 'POST' && url.pathname === '/group/join') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.code) return sendJson(res, 400, { error: 'code_required' });
    const code = String(body.code).replace(/^https:\/\/chat\.whatsapp\.com\//, '').trim();
    const groupId = await sock.groupAcceptInvite(code);
    audit('group_join', {});
    return sendJson(res, 200, { ok: true, groupId });
  }

  if (req.method === 'POST' && url.pathname === '/group/invite-info') {
    const body = await readJson(req);
    if (!body.code) return sendJson(res, 400, { error: 'code_required' });
    if (!requireSock(res)) return;
    const code = String(body.code).replace(/^https:\/\/chat\.whatsapp\.com\//, '').trim();
    const info = await sock.groupGetInviteInfo(code);
    return sendJson(res, 200, { ok: true, info });
  }

  // ---------- Message ops: edit / delete / react / read ----------
  if (req.method === 'POST' && url.pathname === '/message/edit') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.messageId || !body.text) {
      return sendJson(res, 400, { error: 'chatId_messageId_and_text_required' });
    }
    const { key, stored } = messageKeyFor(body.chatId, body.messageId);
    if (stored && !stored.fromMe) {
      return sendJson(res, 400, { error: 'edit_only_own_messages', detail: 'WhatsApp only allows editing your own messages.' });
    }
    const sent = await sock.sendMessage(body.chatId, { text: String(body.text), edit: key });
    audit('message_edit', {});
    return sendJson(res, 200, { ok: true, id: sent?.key?.id || null });
  }

  if (req.method === 'POST' && url.pathname === '/message/delete') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.messageId) return sendJson(res, 400, { error: 'chatId_and_messageId_required' });
    const { key, stored } = messageKeyFor(body.chatId, body.messageId);
    const forEveryone = body.forEveryone !== false;
    if (forEveryone) {
      const sent = await sock.sendMessage(body.chatId, { delete: key });
      audit('message_delete_for_everyone', {});
      return sendJson(res, 200, { ok: true, id: sent?.key?.id || null });
    }
    const timestamp = stored?.timestamp ? Math.floor(new Date(stored.timestamp).getTime() / 1000) : Math.floor(Date.now() / 1000);
    await sock.chatModify({
      deleteForMe: { timestamp, key, deleteMedia: Boolean(body.deleteMedia) },
    }, body.chatId);
    audit('message_delete_for_me', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'POST' && url.pathname === '/message/react') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.messageId || body.emoji === undefined) {
      return sendJson(res, 400, { error: 'chatId_messageId_and_emoji_required' });
    }
    const { key } = messageKeyFor(body.chatId, body.messageId);
    const sent = await sock.sendMessage(body.chatId, {
      react: { text: String(body.emoji), key },
    });
    audit('message_react', {});
    return sendJson(res, 200, { ok: true, id: sent?.key?.id || null });
  }

  if (req.method === 'POST' && url.pathname === '/message/read') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId) return sendJson(res, 400, { error: 'chatId_required' });
    const asc = sortedMessages(body.chatId);
    const ids = Array.isArray(body.messageIds) && body.messageIds.length
      ? body.messageIds
      : asc.filter((m) => !m.fromMe).slice(-20).map((m) => m.id);
    const keys = ids.map((id) => messageKeyFor(body.chatId, id).key);
    if (keys.length) await sock.readMessages(keys);
    await sock.chatModify({ markRead: true, lastMessages: asc.slice(-1) }, body.chatId);
    const chat = chats.get(body.chatId);
    if (chat) { chat.unreadCount = 0; storeChat(chat); }
    audit('message_read', { count: keys.length });
    return sendJson(res, 200, { ok: true, marked: keys.length });
  }

  // ---------- Presence ----------
  if (req.method === 'POST' && url.pathname === '/presence') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    const map = { typing: 'composing', paused: 'paused', recording: 'recording', available: 'available', unavailable: 'unavailable' };
    const type = map[body.type] || null;
    if (!type) return sendJson(res, 400, { error: 'invalid_presence_type', detail: 'Use typing, paused, recording, available, or unavailable.' });
    if ((type === 'composing' || type === 'paused' || type === 'recording') && !body.chatId) {
      return sendJson(res, 400, { error: 'chatId_required_for_chat_presence' });
    }
    await sock.sendPresenceUpdate(type, body.chatId || undefined);
    audit('presence_update', { type });
    return sendJson(res, 200, {
      ok: true,
      note: 'WhatsApp does not allow a persistent fake-online state; typing/available presence is transient and expires on its own.',
    });
  }

  // ---------- Chat management: mute / archive / pin ----------
  if (req.method === 'POST' && (url.pathname === '/chat/mute' || url.pathname === '/chat/unmute')) {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId) return sendJson(res, 400, { error: 'chatId_required' });
    const muting = url.pathname === '/chat/mute';
    const muteValue = muting
      ? Math.floor(Date.now() / 1000) + Math.max(60, Number(body.durationSeconds || 8 * 3600))
      : null;
    await sock.chatModify({ mute: muteValue }, body.chatId);
    audit(muting ? 'chat_mute' : 'chat_unmute', {});
    return sendJson(res, 200, { ok: true, mutedUntil: muting ? new Date(muteValue * 1000).toISOString() : null });
  }

  if (req.method === 'POST' && (url.pathname === '/chat/archive' || url.pathname === '/chat/unarchive')) {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId) return sendJson(res, 400, { error: 'chatId_required' });
    const archiving = url.pathname === '/chat/archive';
    await sock.chatModify({ archive: archiving, lastMessages: sortedMessages(body.chatId).slice(-1) }, body.chatId);
    audit(archiving ? 'chat_archive' : 'chat_unarchive', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'POST' && (url.pathname === '/chat/pin' || url.pathname === '/chat/unpin')) {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId) return sendJson(res, 400, { error: 'chatId_required' });
    const pinning = url.pathname === '/chat/pin';
    await sock.chatModify({ pin: pinning }, body.chatId);
    audit(pinning ? 'chat_pin' : 'chat_unpin', {});
    return sendJson(res, 200, { ok: true });
  }

  // ---------- Block ----------
  if (req.method === 'POST' && (url.pathname === '/contact/block' || url.pathname === '/contact/unblock')) {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    const jid = normalizeJid(body.jid || body.chatId || '');
    if (!jid) return sendJson(res, 400, { error: 'jid_required' });
    const blocking = url.pathname === '/contact/block';
    await sock.updateBlockStatus(jid, blocking ? 'block' : 'unblock');
    audit(blocking ? 'contact_block' : 'contact_unblock', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'GET' && url.pathname === '/blocklist') {
    if (!requireSock(res)) return;
    const list = await sock.fetchBlocklist();
    return sendJson(res, 200, { ok: true, blocked: list });
  }

  // ---------- Status / stories ----------
  if (req.method === 'POST' && url.pathname === '/status/send') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    const kind = body.kind || 'text';
    let content;
    if (kind === 'text') {
      if (!body.text) return sendJson(res, 400, { error: 'text_required' });
      content = { text: String(body.text) };
    } else if (kind === 'image' || kind === 'video') {
      if (!body.path) return sendJson(res, 400, { error: 'path_required' });
      const buffer = fs.readFileSync(path.resolve(String(body.path)));
      content = kind === 'image'
        ? { image: buffer, caption: body.caption || '' }
        : { video: buffer, caption: body.caption || '' };
    } else {
      return sendJson(res, 400, { error: 'invalid_status_kind', detail: 'Use text, image, or video.' });
    }
    const options = {};
    if (Array.isArray(body.audience) && body.audience.length) {
      options.statusJidList = body.audience.map((a) => normalizeJid(a)).filter(Boolean);
    }
    if (body.backgroundColor) options.backgroundColor = body.backgroundColor;
    if (body.font) options.font = body.font;
    const sent = await sock.sendMessage('status@broadcast', content, options);
    audit('status_send', { kind });
    return sendJson(res, 200, { ok: true, id: sent?.key?.id || null });
  }

  if (req.method === 'GET' && url.pathname === '/status/list') {
    return notSupported(res, 'Baileys 6.7.24 exposes no API to list or fetch other people\'s statuses/stories. Sending a status is supported; reading the status feed is not.');
  }

  // ---------- Calls: log only, never initiate ----------
  if (req.method === 'GET' && url.pathname === '/calls') {
    return sendJson(res, 200, { ok: true, calls: callEvents });
  }

  if (req.method === 'GET' && url.pathname === '/call/status') {
    return sendJson(res, 200, {
      ok: false,
      error: 'not_supported',
      detail: 'Baileys 6.7.24 has no API to initiate WhatsApp voice/video calls. Incoming call events are logged (see /calls); calls cannot be placed from this server.',
      recentCalls: callEvents,
    });
  }

  // ---------- Channels / newsletters ----------
  if (req.method === 'GET' && url.pathname === '/newsletter/list') {
    return notSupported(res, 'Baileys 6.7.24 exposes newsletter metadata/follow/unfollow/messages by JID, but no API to enumerate the channels you follow. Pass a channel JID to the other newsletter tools.');
  }

  if (req.method === 'POST' && (url.pathname === '/newsletter/follow' || url.pathname === '/newsletter/unfollow')) {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.jid) return sendJson(res, 400, { error: 'jid_required' });
    const following = url.pathname === '/newsletter/follow';
    if (following) await sock.newsletterFollow(body.jid);
    else await sock.newsletterUnfollow(body.jid);
    audit(following ? 'newsletter_follow' : 'newsletter_unfollow', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'GET' && url.pathname === '/newsletter/metadata') {
    const jid = url.searchParams.get('jid');
    if (!jid) return sendJson(res, 400, { error: 'jid_required' });
    if (!requireSock(res)) return;
    const meta = await sock.newsletterMetadata('jid', jid);
    return sendJson(res, 200, { ok: true, metadata: meta });
  }

  if (req.method === 'GET' && url.pathname === '/newsletter/messages') {
    const jid = url.searchParams.get('jid');
    if (!jid) return sendJson(res, 400, { error: 'jid_required' });
    if (!requireSock(res)) return;
    const count = Math.min(Number(url.searchParams.get('count') || 20), 100);
    const messages = await sock.newsletterFetchMessages(jid, count);
    return sendJson(res, 200, { ok: true, messages });
  }

  if (req.method === 'GET' && url.pathname === '/newsletter/subscribers') {
    const jid = url.searchParams.get('jid');
    if (!jid) return sendJson(res, 400, { error: 'jid_required' });
    if (!requireSock(res)) return;
    const subscribers = await sock.newsletterSubscribers(jid);
    return sendJson(res, 200, { ok: true, subscribers });
  }

  if (req.method === 'POST' && (url.pathname === '/newsletter/mute' || url.pathname === '/newsletter/unmute')) {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.jid) return sendJson(res, 400, { error: 'jid_required' });
    if (url.pathname === '/newsletter/mute') await sock.newsletterMute(body.jid);
    else await sock.newsletterUnmute(body.jid);
    audit(url.pathname === '/newsletter/mute' ? 'newsletter_mute' : 'newsletter_unmute', {});
    return sendJson(res, 200, { ok: true });
  }

  // ---------- Polls ----------
  if (req.method === 'POST' && url.pathname === '/poll/create') {
    if (blockedByKillSwitch(res) || blockedBySendsGate(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.chatId || !body.name || !Array.isArray(body.options) || body.options.length < 2) {
      return sendJson(res, 400, { error: 'chatId_name_and_at_least_two_options_required' });
    }
    const sent = await sock.sendMessage(body.chatId, {
      poll: {
        name: String(body.name),
        values: body.options.map(String),
        selectableCount: Math.max(1, Math.min(Number(body.selectableCount || 1), body.options.length)),
      },
    });
    audit('poll_create', {});
    return sendJson(res, 200, { ok: true, id: sent?.key?.id || null });
  }

  if (req.method === 'POST' && url.pathname === '/poll/vote') {
    return notSupported(res, 'Baileys 6.7.24 can create polls and receive poll votes, but its sendMessage builder has no poll-vote (pollUpdate) content type, so voting from this server is not implemented. Vote from the WhatsApp app instead.');
  }

  // ---------- Profile / account ----------
  if (req.method === 'POST' && url.pathname === '/profile/name') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.name) return sendJson(res, 400, { error: 'name_required' });
    await sock.updateProfileName(String(body.name));
    audit('profile_update_name', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'POST' && url.pathname === '/profile/picture') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (!body.path) return sendJson(res, 400, { error: 'path_required' });
    const me = sock.user?.id;
    if (!me) return sendJson(res, 503, { error: 'socket_not_ready' });
    const buffer = fs.readFileSync(path.resolve(String(body.path)));
    await sock.updateProfilePicture(me, buffer);
    audit('profile_update_picture', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'POST' && url.pathname === '/profile/about') {
    if (blockedByKillSwitch(res)) return;
    if (!requireSock(res)) return;
    const body = await readJson(req);
    if (body.text === undefined) return sendJson(res, 400, { error: 'text_required' });
    await sock.updateProfileStatus(String(body.text));
    audit('profile_update_about', {});
    return sendJson(res, 200, { ok: true });
  }

  if (req.method === 'GET' && url.pathname === '/profile/picture') {
    const jid = url.searchParams.get('jid');
    if (!jid) return sendJson(res, 400, { error: 'jid_required' });
    if (!requireSock(res)) return;
    const type = url.searchParams.get('type') === 'image' ? 'image' : 'preview';
    const pictureUrl = await sock.profilePictureUrl(jid, type);
    return sendJson(res, 200, { ok: true, url: pictureUrl || null });
  }

  if (req.method === 'GET' && url.pathname === '/profile/about') {
    const jid = url.searchParams.get('jid');
    if (!jid) return sendJson(res, 400, { error: 'jid_required' });
    if (!requireSock(res)) return;
    const result = await sock.fetchStatus(jid);
    const about = Array.isArray(result) ? (result[0]?.status ?? result[0] ?? null) : null;
    return sendJson(res, 200, { ok: true, about });
  }

  // ---------- Logout ----------
  if (req.method === 'POST' && url.pathname === '/logout') {
    if (blockedByKillSwitch(res)) return;
    if (!sock) return sendJson(res, 503, { error: 'socket_not_ready' });
    const current = sock;
    sock = null;
    connectionState = 'logged_out';
    try { await current.logout(); } catch (err) { lastError = String(err?.message || err); }
    try { if (typeof current.end === 'function') current.end(); } catch { /* already closed */ }
    audit('logout', {});
    return sendJson(res, 200, {
      ok: true,
      note: 'Session files were NOT deleted. To fully remove the linked device, delete data/sessions/whatsapp/ manually (rm -rf data/sessions/whatsapp) and restart the bridge to link again.',
    });
  }

  return sendJson(res, 404, { error: 'not_found' });
}

const server = http.createServer((req, res) => {
  handle(req, res).catch((err) => {
    lastError = String(err?.message || err);
    audit('http_error', { path: req.url });
    sendJson(res, 500, { error: 'internal_error' });
  });
});

server.listen(PORT, HOST, () => {
  audit('bridge_listening', { port: PORT, sendsEnabled: SENDS_ENABLED });
  console.log(`whatsapp bridge listening on http://${HOST}:${PORT}`);
});

startSocket().catch((err) => {
  lastError = String(err?.message || err);
  connectionState = 'failed';
  audit('socket_start_failed', {});
  console.error('socket start failed');
});
