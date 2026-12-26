import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { createServer } from 'node:http';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';
import { BerryProtocol } from 'berryprotocol';
import QRCode from 'qrcode';

const __dir = path.dirname(fileURLToPath(import.meta.url));
dotenv.config({ path: path.resolve(__dir, '..', '.env') });

const PORT = Number(process.env.WHATSAPP_GATEWAY_PORT || process.env.BERRY_GATEWAY_PORT || 26031);
const API_KEY = String(
  process.env.WHATSAPP_GATEWAY_API_KEY || process.env.BERRY_WHATSAPP_API_KEY || ''
).trim();
const SESSION_ID = process.env.WHATSAPP_SESSION_ID || 'vidyasetu-whatsapp-session';
const MAX_BODY_BYTES = 64 * 1024;
const LOOPBACK_IPS = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1']);
const PROXY_HEADERS = ['x-forwarded-for', 'forwarded', 'x-real-ip', 'cf-connecting-ip'];
const AUTH_DIR = path.join(__dir, 'data', 'whatsapp-auth');
fs.mkdirSync(AUTH_DIR, { recursive: true });

if (!API_KEY) {
  console.warn('[VidyaSetu WhatsApp Gateway] WHATSAPP_GATEWAY_API_KEY is empty. All routes are locked (404) until set in .env.');
}

let connected = false;
let latestQrDataUrl = null;
let lastConnectedAt = null;

function formatJid(raw) {
  let digits = String(raw || '').replace(/\D/g, '');
  if (digits.length === 10) digits = `91${digits}`;
  else if (digits.length === 11 && digits.startsWith('0')) digits = `91${digits.slice(1)}`;
  return digits ? `${digits}@s.whatsapp.net` : '';
}

const client = new BerryProtocol({
  sessionId: SESSION_ID,
  authFolder: AUTH_DIR,
  databasePath: path.join(__dir, 'data', 'whatsapp-store.db'),
});

client.on('qr', async qr => {
  connected = false;
  try {
    latestQrDataUrl = await QRCode.toDataURL(qr);
  } catch {
    latestQrDataUrl = null;
  }
});

client.on('ready', () => {
  connected = true;
  latestQrDataUrl = null;
  lastConnectedAt = new Date().toISOString();
  console.log('[VidyaSetu WhatsApp Gateway] Connected');
});

client.on('disconnected', () => {
  connected = false;
});

function isPrivateAuthorized(req) {
  const ip = String(req.socket?.remoteAddress || '');
  if (!LOOPBACK_IPS.has(ip)) return false;
  if (PROXY_HEADERS.some(h => req.headers[h])) return false;
  if (!API_KEY) return false;
  if (req.headers['x-vidyasetu-internal'] !== '1') return false;
  const expected = Buffer.from(`Bearer ${API_KEY}`);
  const actual = Buffer.from(String(req.headers.authorization || ''));
  return expected.length === actual.length && crypto.timingSafeEqual(expected, actual);
}

function sendJson(res, status, data) {
  res.writeHead(status, {
    'Content-Type': 'application/json',
    'X-Content-Type-Options': 'nosniff',
    'X-Robots-Tag': 'noindex, nofollow',
    'Cache-Control': 'no-store',
  });
  res.end(JSON.stringify(data));
}

const server = createServer(async (req, res) => {
  if (!isPrivateAuthorized(req)) {
    return sendJson(res, 404, { error: 'Not found' });
  }
  if (req.url === '/healthz' && req.method === 'GET') {
    return sendJson(res, 200, { ok: true, connected });
  }
  if (req.url === '/api/status' && req.method === 'GET') {
    return sendJson(res, 200, { connected, lastConnectedAt, qr: latestQrDataUrl });
  }
  if (req.url === '/api/send' && req.method === 'POST') {
    let raw = '';
    for await (const chunk of req) {
      raw += chunk;
      if (raw.length > MAX_BODY_BYTES) {
        return sendJson(res, 413, { success: false, error: 'Payload too large' });
      }
    }
    try {
      const { to, text } = JSON.parse(raw || '{}');
      const jid = formatJid(to);
      if (!jid || !text) return sendJson(res, 400, { success: false, error: 'Missing to or text' });
      if (!connected) return sendJson(res, 503, { success: false, error: 'WhatsApp not connected' });
      const result = await client.sendMessage(jid, String(text));
      return sendJson(res, 200, { success: true, messageId: result?.key?.id || 'WA-GW' });
    } catch {
      return sendJson(res, 500, { success: false, error: 'Send failed' });
    }
  }
  sendJson(res, 404, { error: 'Not found' });
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`[VidyaSetu WhatsApp Gateway] Private loopback gateway listening on 127.0.0.1:${PORT}`);
});

client.connectWithQr().catch(err => {
  console.error('[VidyaSetu WhatsApp Gateway] Connection error:', err?.message || err);
});
