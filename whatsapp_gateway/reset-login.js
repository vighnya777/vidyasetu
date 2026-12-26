import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';

const __dir = path.dirname(fileURLToPath(import.meta.url));
dotenv.config({ path: path.resolve(__dir, '..', '.env') });

const sessionId = process.env.WHATSAPP_SESSION_ID || 'vidyasetu-whatsapp-session';
const sessionDir = path.join(__dir, 'data', 'whatsapp-auth', sessionId);
if (fs.existsSync(sessionDir)) {
  const backup = `${sessionDir}.backup-${new Date().toISOString().replace(/[:.]/g, '-')}`;
  fs.renameSync(sessionDir, backup);
  console.log(`Backed up session to ${backup}`);
} else {
  console.log('No existing session to reset.');
}
