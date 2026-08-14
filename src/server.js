import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { createApp } from './app.js';

const port = Number(process.env.PORT);
if (!Number.isInteger(port)) throw new Error('PORT environment variable is required');

fs.mkdirSync('data', { recursive: true });
const passwordPath = path.resolve('data/admin-password.txt');
let adminPassword = process.env.ADMIN_PASSWORD;
if (!adminPassword) {
  adminPassword = fs.existsSync(passwordPath)
    ? fs.readFileSync(passwordPath, 'utf8').trim()
    : crypto.randomBytes(6).toString('base64url');
  if (!fs.existsSync(passwordPath)) fs.writeFileSync(passwordPath, `${adminPassword}\n`, { mode: 0o600 });
  console.log(`[lottery] Persistent admin password: ${adminPassword}`);
}

const { app, close } = createApp({ databasePath: path.resolve('data/lottery.sqlite'), adminPassword });
const server = app.listen(port, '0.0.0.0', () => console.log(`[lottery] Listening on 0.0.0.0:${port}`));

function shutdown() {
  server.close(() => { close(); process.exit(0); });
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
