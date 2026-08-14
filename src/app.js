import crypto from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import Database from 'better-sqlite3';
import cookieParser from 'cookie-parser';
import ExcelJS from 'exceljs';
import express from 'express';
import QRCode from 'qrcode';

const here = path.dirname(fileURLToPath(import.meta.url));
const publicDir = path.resolve(here, '../public');

function maskPhone(phone) {
  return `${phone.slice(0, 3)}****${phone.slice(-4)}`;
}

function createSchema(db) {
  db.pragma('journal_mode = WAL');
  db.pragma('busy_timeout = 5000');
  db.exec(`
    CREATE TABLE IF NOT EXISTS participants (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      phone TEXT NOT NULL UNIQUE,
      created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS prizes (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL,
      winner_count INTEGER NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS winners (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      prize_id INTEGER NOT NULL REFERENCES prizes(id),
      participant_id INTEGER NOT NULL UNIQUE REFERENCES participants(id),
      draw_round_id TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
  `);
}

function publicState(db, draw) {
  const participantCount = db.prepare('SELECT COUNT(*) count FROM participants').get().count;
  const recentParticipants = db.prepare('SELECT id, phone FROM participants ORDER BY id DESC LIMIT 30').all()
    .map((row) => ({ id: row.id, phoneMasked: maskPhone(row.phone) }));
  const winners = db.prepare(`
    SELECT w.participant_id participantId, p.phone, pr.name prizeName, w.created_at createdAt
    FROM winners w JOIN participants p ON p.id = w.participant_id
    JOIN prizes pr ON pr.id = w.prize_id ORDER BY w.id DESC
  `).all().map((row) => ({ ...row, phoneMasked: maskPhone(row.phone), phone: undefined }));
  return { participantCount, recentParticipants, winners, draw };
}

export function createApp({ databasePath, adminPassword }) {
  const db = new Database(databasePath);
  createSchema(db);
  const app = express();
  const sessions = new Set();
  const streams = new Set();
  const completedRounds = new Map();
  let draw = { status: 'idle', prizeId: null, prizeName: null, roundId: null, winners: [] };

  app.disable('x-powered-by');
  app.use(express.json({ limit: '32kb' }));
  app.use(cookieParser());

  function broadcast() {
    const payload = `event: state\ndata: ${JSON.stringify(publicState(db, draw))}\n\n`;
    for (const response of streams) response.write(payload);
  }

  function requireAdmin(req, res, next) {
    if (!sessions.has(req.cookies.lottery_session)) return res.status(401).json({ error: '请先登录主持人后台' });
    next();
  }

  app.get('/api/health', (req, res) => res.json({ ok: true }));
  app.get('/api/public-state', (req, res) => res.json(publicState(db, draw)));
  app.get('/api/qr', async (req, res, next) => {
    try {
      const origin = String(req.query.origin || `${req.protocol}://${req.get('host')}`).replace(/\/$/, '');
      const registrationUrl = `${origin}/register`;
      const dataUrl = await QRCode.toDataURL(registrationUrl, { width: 720, margin: 2, color: { dark: '#031225', light: '#f0f9ff' } });
      res.json({ origin: registrationUrl, dataUrl });
    } catch (error) { next(error); }
  });
  app.get('/api/events', (req, res) => {
    res.set({ 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' });
    res.flushHeaders();
    streams.add(res);
    res.write(`event: state\ndata: ${JSON.stringify(publicState(db, draw))}\n\n`);
    const heartbeat = setInterval(() => res.write(': heartbeat\n\n'), 15000);
    req.on('close', () => { clearInterval(heartbeat); streams.delete(res); });
  });

  app.post('/api/register', (req, res) => {
    const phone = String(req.body?.phone ?? '').trim();
    if (!/^1\d{10}$/.test(phone)) return res.status(400).json({ error: '请输入正确的 11 位手机号' });
    const existing = db.prepare('SELECT * FROM participants WHERE phone = ?').get(phone);
    if (existing) return res.json({ duplicate: true, participant: { id: existing.id, phoneMasked: maskPhone(existing.phone) } });
    const now = new Date().toISOString();
    try {
      const result = db.prepare('INSERT INTO participants (phone, created_at) VALUES (?, ?)').run(phone, now);
      const participant = { id: Number(result.lastInsertRowid), phoneMasked: maskPhone(phone) };
      broadcast();
      return res.status(201).json({ duplicate: false, participant });
    } catch (error) {
      if (error.code === 'SQLITE_CONSTRAINT_UNIQUE') {
        const participant = db.prepare('SELECT * FROM participants WHERE phone = ?').get(phone);
        return res.json({ duplicate: true, participant: { id: participant.id, phoneMasked: maskPhone(participant.phone) } });
      }
      throw error;
    }
  });

  app.post('/api/admin/login', (req, res) => {
    const supplied = Buffer.from(String(req.body?.password ?? ''));
    const expected = Buffer.from(adminPassword);
    if (supplied.length !== expected.length || !crypto.timingSafeEqual(supplied, expected)) {
      return res.status(401).json({ error: '管理密码不正确' });
    }
    const token = crypto.randomBytes(32).toString('hex');
    sessions.add(token);
    res.cookie('lottery_session', token, { httpOnly: true, sameSite: 'strict', secure: false, maxAge: 12 * 60 * 60 * 1000 });
    res.json({ ok: true });
  });

  app.get('/api/admin/session', (req, res) => {
    res.json({ authenticated: sessions.has(req.cookies.lottery_session) });
  });

  app.post('/api/admin/logout', requireAdmin, (req, res) => {
    sessions.delete(req.cookies.lottery_session);
    res.clearCookie('lottery_session');
    res.json({ ok: true });
  });

  app.get('/api/admin/state', requireAdmin, (req, res) => {
    const state = publicState(db, draw);
    const participants = db.prepare('SELECT id, phone, created_at createdAt FROM participants ORDER BY id DESC').all()
      .map((row) => ({ id: row.id, phoneMasked: maskPhone(row.phone), createdAt: row.createdAt }));
    const prizes = db.prepare(`
      SELECT pr.id, pr.name, pr.winner_count winnerCount, COUNT(w.id) actualWinnerCount
      FROM prizes pr LEFT JOIN winners w ON w.prize_id = pr.id
      GROUP BY pr.id ORDER BY pr.id
    `).all();
    res.json({ ...state, participants, prizes });
  });

  app.post('/api/admin/prizes', requireAdmin, (req, res) => {
    const name = String(req.body?.name ?? '').trim();
    const winnerCount = Number(req.body?.winnerCount);
    if (!name || name.length > 40 || !Number.isInteger(winnerCount) || winnerCount < 1 || winnerCount > 200) {
      return res.status(400).json({ error: '请填写奖项名称和 1-200 的中奖人数' });
    }
    const now = new Date().toISOString();
    const result = db.prepare('INSERT INTO prizes (name, winner_count, created_at, updated_at) VALUES (?, ?, ?, ?)').run(name, winnerCount, now, now);
    const prize = { id: Number(result.lastInsertRowid), name, winnerCount };
    broadcast();
    res.status(201).json({ prize });
  });

  app.delete('/api/admin/prizes/:id', requireAdmin, (req, res) => {
    const id = Number(req.params.id);
    const prize = db.prepare('SELECT id FROM prizes WHERE id = ?').get(id);
    if (!prize) return res.status(404).json({ error: '奖项不存在' });
    if (draw.status === 'rolling' && draw.prizeId === id) return res.status(409).json({ error: '正在抽取的奖项不能删除' });
    const roundIds = db.prepare('SELECT DISTINCT draw_round_id roundId FROM winners WHERE prize_id = ?').all(id);
    db.transaction(() => {
      db.prepare('DELETE FROM winners WHERE prize_id = ?').run(id);
      db.prepare('DELETE FROM prizes WHERE id = ?').run(id);
    })();
    for (const { roundId } of roundIds) completedRounds.delete(roundId);
    if (draw.prizeId === id) draw = { status: 'idle', prizeId: null, prizeName: null, roundId: null, winners: [] };
    broadcast();
    res.json({ ok: true });
  });

  app.post('/api/admin/draw/start', requireAdmin, (req, res) => {
    if (draw.status === 'rolling') return res.status(409).json({ error: '已有奖项正在抽取' });
    const prize = db.prepare('SELECT id, name, winner_count winnerCount FROM prizes WHERE id = ?').get(Number(req.body?.prizeId));
    if (!prize) return res.status(404).json({ error: '奖项不存在' });
    const roundId = crypto.randomUUID();
    draw = { status: 'rolling', prizeId: prize.id, prizeName: prize.name, winnerCount: prize.winnerCount, roundId, winners: [] };
    broadcast();
    res.json({ roundId, draw });
  });

  const commitDraw = db.transaction((current) => {
    const candidates = db.prepare(`
      SELECT id, phone FROM participants WHERE id NOT IN (SELECT participant_id FROM winners)
      ORDER BY RANDOM() LIMIT ?
    `).all(current.winnerCount);
    if (candidates.length < current.winnerCount) return null;
    const now = new Date().toISOString();
    const insert = db.prepare('INSERT INTO winners (prize_id, participant_id, draw_round_id, created_at) VALUES (?, ?, ?, ?)');
    for (const candidate of candidates) insert.run(current.prizeId, candidate.id, current.roundId, now);
    return candidates.map((candidate) => ({ participantId: candidate.id, phoneMasked: maskPhone(candidate.phone), prizeName: current.prizeName, createdAt: now }));
  });

  app.post('/api/admin/draw/stop', requireAdmin, (req, res) => {
    const roundId = String(req.body?.roundId ?? '');
    if (completedRounds.has(roundId)) return res.json({ winners: completedRounds.get(roundId), idempotent: true });
    if (draw.status !== 'rolling' || draw.roundId !== roundId) return res.status(409).json({ error: '抽奖轮次已失效，请刷新后重试' });
    const winners = commitDraw(draw);
    if (!winners) return res.status(409).json({ error: '剩余未中奖参与者不足，无法完成本轮抽奖' });
    completedRounds.set(roundId, winners);
    draw = { ...draw, status: 'revealed', winners };
    broadcast();
    res.json({ winners });
  });

  app.get('/api/admin/export', requireAdmin, async (req, res, next) => {
    try {
      const workbook = new ExcelJS.Workbook();
      const participants = workbook.addWorksheet('报名名单');
      participants.columns = [
        { header: '参与编号', key: 'id', width: 12 }, { header: '手机号', key: 'phone', width: 18 },
        { header: '报名时间', key: 'createdAt', width: 28 }, { header: '是否中奖', key: 'won', width: 12 }
      ];
      participants.addRows(db.prepare(`SELECT p.id, p.phone, p.created_at createdAt,
        CASE WHEN w.id IS NULL THEN '否' ELSE '是' END won FROM participants p LEFT JOIN winners w ON w.participant_id = p.id ORDER BY p.id`).all());
      const winnersSheet = workbook.addWorksheet('中奖结果');
      winnersSheet.columns = [
        { header: '奖项', key: 'prize', width: 18 }, { header: '手机号', key: 'phone', width: 18 },
        { header: '中奖时间', key: 'createdAt', width: 28 }, { header: '轮次', key: 'roundId', width: 38 }
      ];
      winnersSheet.addRows(db.prepare(`SELECT pr.name prize, p.phone, w.created_at createdAt, w.draw_round_id roundId
        FROM winners w JOIN participants p ON p.id = w.participant_id JOIN prizes pr ON pr.id = w.prize_id ORDER BY w.id`).all());
      const prizesSheet = workbook.addWorksheet('奖项设置');
      prizesSheet.columns = [
        { header: '奖项', key: 'name', width: 20 }, { header: '计划人数', key: 'winnerCount', width: 12 }, { header: '实际人数', key: 'actualCount', width: 12 }
      ];
      prizesSheet.addRows(db.prepare(`SELECT pr.name, pr.winner_count winnerCount, COUNT(w.id) actualCount
        FROM prizes pr LEFT JOIN winners w ON w.prize_id = pr.id GROUP BY pr.id ORDER BY pr.id`).all());
      const date = new Date().toISOString().slice(0, 10);
      res.set('Content-Disposition', `attachment; filename="lottery-${date}.xlsx"`);
      res.set('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
      await workbook.xlsx.write(res);
      res.end();
    } catch (error) { next(error); }
  });

  app.get('/', (req, res) => res.sendFile(path.join(publicDir, 'admin.html')));
  app.get('/register', (req, res) => res.sendFile(path.join(publicDir, 'index.html')));
  app.use(express.static(publicDir, { extensions: ['html'] }));
  app.get('/admin', (req, res) => res.sendFile(path.join(publicDir, 'admin.html')));
  app.get('/screen', (req, res) => res.sendFile(path.join(publicDir, 'screen.html')));
  app.use((error, req, res, next) => {
    console.error(error);
    if (res.headersSent) return next(error);
    res.status(500).json({ error: '服务暂时不可用，请稍后重试' });
  });

  return { app, close: () => { for (const stream of streams) stream.end(); db.close(); } };
}
