import assert from 'node:assert/strict';
import { afterEach, beforeEach, describe, test } from 'node:test';
import request from 'supertest';
import { createApp } from '../src/app.js';

describe('event lottery API', () => {
  let app;
  let close;

  beforeEach(() => {
    ({ app, close } = createApp({ databasePath: ':memory:', adminPassword: 'test-secret' }));
  });

  afterEach(() => close());

  test('registers one participant and treats duplicate registration as idempotent', async () => {
    const first = await request(app).post('/api/register').send({ phone: '13800138000' });
    const duplicate = await request(app).post('/api/register').send({ phone: '13800138000' });
    const state = await request(app).get('/api/public-state');

    assert.equal(first.status, 201);
    assert.equal(duplicate.status, 200);
    assert.equal(duplicate.body.duplicate, true);
    assert.equal(first.body.participant.id, duplicate.body.participant.id);
    assert.equal(state.body.participantCount, 1);
    assert.equal(first.body.participant.phoneMasked, '138****8000');
  });

  test('rejects invalid phone numbers', async () => {
    const response = await request(app).post('/api/register').send({ phone: '123' });
    assert.equal(response.status, 400);
    assert.match(response.body.error, /手机号/);
  });

  test('requires an authenticated admin session', async () => {
    const response = await request(app).get('/api/admin/state');
    assert.equal(response.status, 401);
  });

  test('reports session status without producing an authentication error', async () => {
    const response = await request(app).get('/api/admin/session');
    assert.equal(response.status, 200);
    assert.equal(response.body.authenticated, false);
  });

  test('draws winners without repeating participants across prizes', async () => {
    const agent = request.agent(app);
    await agent.post('/api/admin/login').send({ password: 'test-secret' }).expect(200);
    for (let index = 0; index < 5; index += 1) {
      await request(app).post('/api/register').send({ phone: `1380013800${index}` }).expect(201);
    }

    const firstPrize = await agent.post('/api/admin/prizes').send({ name: '一等奖', winnerCount: 2 }).expect(201);
    const firstStart = await agent.post('/api/admin/draw/start').send({ prizeId: firstPrize.body.prize.id }).expect(200);
    const firstDraw = await agent.post('/api/admin/draw/stop').send({ roundId: firstStart.body.roundId }).expect(200);

    const secondPrize = await agent.post('/api/admin/prizes').send({ name: '二等奖', winnerCount: 2 }).expect(201);
    const secondStart = await agent.post('/api/admin/draw/start').send({ prizeId: secondPrize.body.prize.id }).expect(200);
    const secondDraw = await agent.post('/api/admin/draw/stop').send({ roundId: secondStart.body.roundId }).expect(200);

    const winnerIds = [...firstDraw.body.winners, ...secondDraw.body.winners].map((winner) => winner.participantId);
    assert.equal(new Set(winnerIds).size, 4);
  });

  test('does not create partial results when candidates are insufficient', async () => {
    const agent = request.agent(app);
    await agent.post('/api/admin/login').send({ password: 'test-secret' }).expect(200);
    await request(app).post('/api/register').send({ phone: '13900139000' }).expect(201);
    const prize = await agent.post('/api/admin/prizes').send({ name: '幸运奖', winnerCount: 2 }).expect(201);
    const start = await agent.post('/api/admin/draw/start').send({ prizeId: prize.body.prize.id }).expect(200);
    await agent.post('/api/admin/draw/stop').send({ roundId: start.body.roundId }).expect(409);
    const state = await agent.get('/api/admin/state').expect(200);
    assert.equal(state.body.winners.length, 0);
  });

  test('returns the committed result when stop is retried for the same round', async () => {
    const agent = request.agent(app);
    await agent.post('/api/admin/login').send({ password: 'test-secret' }).expect(200);
    await request(app).post('/api/register').send({ phone: '13700137000' }).expect(201);
    const prize = await agent.post('/api/admin/prizes').send({ name: '特等奖', winnerCount: 1 }).expect(201);
    const start = await agent.post('/api/admin/draw/start').send({ prizeId: prize.body.prize.id }).expect(200);
    const first = await agent.post('/api/admin/draw/stop').send({ roundId: start.body.roundId }).expect(200);
    const retry = await agent.post('/api/admin/draw/stop').send({ roundId: start.body.roundId }).expect(200);
    assert.deepEqual(retry.body.winners, first.body.winners);
  });

  test('deletes an awarded prize and restores its winners to the candidate pool', async () => {
    const agent = request.agent(app);
    await agent.post('/api/admin/login').send({ password: 'test-secret' }).expect(200);
    await request(app).post('/api/register').send({ phone: '13500135000' }).expect(201);

    const firstPrize = await agent.post('/api/admin/prizes').send({ name: '一等奖', winnerCount: 1 }).expect(201);
    const firstStart = await agent.post('/api/admin/draw/start').send({ prizeId: firstPrize.body.prize.id }).expect(200);
    await agent.post('/api/admin/draw/stop').send({ roundId: firstStart.body.roundId }).expect(200);

    const stateAfterDraw = await agent.get('/api/admin/state').expect(200);
    assert.equal(stateAfterDraw.body.prizes[0].actualWinnerCount, 1);

    await agent.delete(`/api/admin/prizes/${firstPrize.body.prize.id}`).expect(200);
    const stateAfterDelete = await agent.get('/api/admin/state').expect(200);
    assert.equal(stateAfterDelete.body.prizes.length, 0);
    assert.equal(stateAfterDelete.body.winners.length, 0);
    assert.equal(stateAfterDelete.body.participantCount, 1);
    assert.equal(stateAfterDelete.body.draw.status, 'idle');
    await agent.post('/api/admin/draw/stop').send({ roundId: firstStart.body.roundId }).expect(409);

    const secondPrize = await agent.post('/api/admin/prizes').send({ name: '复抽奖', winnerCount: 1 }).expect(201);
    const secondStart = await agent.post('/api/admin/draw/start').send({ prizeId: secondPrize.body.prize.id }).expect(200);
    const secondDraw = await agent.post('/api/admin/draw/stop').send({ roundId: secondStart.body.roundId }).expect(200);
    assert.equal(secondDraw.body.winners[0].phoneMasked, '135****5000');
  });

  test('returns not found when deleting a missing prize', async () => {
    const agent = request.agent(app);
    await agent.post('/api/admin/login').send({ password: 'test-secret' }).expect(200);
    const response = await agent.delete('/api/admin/prizes/999').expect(404);
    assert.match(response.body.error, /奖项不存在/);
  });

  test('exports a valid Excel workbook for an authenticated admin', async () => {
    const agent = request.agent(app);
    await agent.post('/api/admin/login').send({ password: 'test-secret' }).expect(200);
    await request(app).post('/api/register').send({ phone: '13600136000' }).expect(201);
    const response = await agent.get('/api/admin/export').buffer(true).parse((res, callback) => {
      const chunks = [];
      res.on('data', (chunk) => chunks.push(chunk));
      res.on('end', () => callback(null, Buffer.concat(chunks)));
    }).expect(200);
    assert.match(response.headers['content-type'], /spreadsheetml/);
    assert.equal(response.body.subarray(0, 2).toString(), 'PK');
  });

  test('generates a public registration QR code', async () => {
    const response = await request(app).get('/api/qr?origin=https%3A%2F%2Fevent.example').expect(200);
    assert.equal(response.body.origin, 'https://event.example/register');
    assert.match(response.body.dataUrl, /^data:image\/png;base64,/);
  });

  test('opens the host console at root and exposes registration at a stable path', async () => {
    const host = await request(app).get('/').expect(200);
    const register = await request(app).get('/register').expect(200);
    assert.match(host.text, /主持人后台/);
    assert.match(register.text, /每日抽奖|活动报名/);
  });

  test('provides persistent registration and draw navigation from the host console', async () => {
    const host = await request(app).get('/').expect(200);

    assert.match(host.text, /<a[^>]+href="\/screen\?view=register"[^>]+target="_blank"[^>]*>扫码报名<\/a>/);
    assert.match(host.text, /<a[^>]+href="\/screen"[^>]+target="_blank"[^>]*>大屏抽奖<\/a>/);
    assert.doesNotMatch(host.text, />打开大屏<\/a>/);
  });

  test('explains the effect of deleting an awarded prize in the confirmation prompt', async () => {
    const script = await request(app).get('/admin.js').expect(200);
    assert.match(script.text, /将同时删除该奖项的全部中奖记录，中奖者会恢复抽奖资格/);
    assert.match(script.text, /确定删除这个奖项/);
  });

  test('serves the draw screen from a React application bundle', async () => {
    const screen = await request(app).get('/screen').expect(200);

    assert.match(screen.text, /<div id="screen-root"><\/div>/);
    assert.match(screen.text, /<script type="module" src="\/screen-bundle\.js"><\/script>/);
    await request(app).get('/screen-bundle.js').expect(200);
  });

});
