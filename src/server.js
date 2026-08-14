import fs from 'node:fs';
import path from 'node:path';
import { createApp } from './app.js';

const port = Number(process.env.PORT);
if (!Number.isInteger(port)) throw new Error('PORT environment variable is required');

fs.mkdirSync('data', { recursive: true });
const { app, close } = createApp({ databasePath: path.resolve('data/lottery.sqlite') });
const server = app.listen(port, '0.0.0.0', () => console.log(`[lottery] Listening on 0.0.0.0:${port}`));

function shutdown() {
  server.close(() => { close(); process.exit(0); });
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
