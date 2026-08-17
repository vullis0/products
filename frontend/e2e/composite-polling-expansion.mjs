import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import http from 'node:http'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '../..')
const RESULTS = join(HERE, 'results')
const PYTHON = process.env.YSGK_PYTHON || join(ROOT, '.venv/bin/python')
const PORT = 8879
const BASE = `http://127.0.0.1:${PORT}`
const CASE_ID = '泰依申〔2026〕330号'
const PASSWORD = process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin'
const SYSTEM_CHROME = process.env.PLAYWRIGHT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const databaseDir = mkdtempSync(join(tmpdir(), 'ysgk-polling-expansion-'))
const env = {
  ...process.env,
  YSGK_DB_PATH: join(databaseDir, 'test.db'),
  AUTH_ENFORCE: '1',
  CASE_ANALYSIS_AUTOSTART: '0',
  PORT: String(PORT),
  LLM_API_KEY: '',
  DEEPSEEK_API_KEY: '',
}

const ping = () => new Promise((resolvePing) => {
  http.get(`${BASE}/api/health`, (response) => resolvePing(response.statusCode === 200))
    .on('error', () => resolvePing(false))
})

let server
let browser
try {
  mkdirSync(RESULTS, { recursive: true })
  execFileSync('rsync', ['-a', `${join(ROOT, 'frontend/dist')}/`, `${join(ROOT, 'web')}/`], {
    cwd: ROOT,
    stdio: 'ignore',
  })
  execFileSync(PYTHON, ['-c', 'from server import db; db.init_db(force=True)'], {
    cwd: ROOT,
    env,
    stdio: 'ignore',
  })
  execFileSync(PYTHON, ['-c', [
    'from server import db',
    'c=db.get_conn()',
    "c.execute(\"INSERT INTO cases(id,applicant,content,composite,status,ai_state,ai_done) VALUES(?,?,?,?,?,?,?)\", ('泰依申〔2026〕330号','测试申请人','申请公开多项政府信息',1,'办理中','running',0))",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,text_resolved,retrieval_state) VALUES(?,?,?,?,?)\", ('泰依申〔2026〕330号',1,'申请公开该项目信息','申请公开青云工程信息','searching'))",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,retrieval_state) VALUES(?,?,?,?)\", ('泰依申〔2026〕330号',2,'申请公开第二项政府信息','pending'))",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,retrieval_state) VALUES(?,?,?,?)\", ('泰依申〔2026〕330号',3,'申请公开第三项政府信息','pending'))",
    'c.commit()',
  ].join('; ')], {
    cwd: ROOT,
    env,
    stdio: 'ignore',
  })
  server = spawn(
    PYTHON,
    ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(PORT)],
    { cwd: ROOT, env, stdio: 'ignore' },
  )
  let ready = false
  for (let attempt = 0; attempt < 60; attempt++) {
    if (await ping()) {
      ready = true
      break
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 500))
  }
  assert.equal(ready, true, '隔离测试服务应正常启动')

  browser = await chromium.launch({
    headless: true,
    ...(existsSync(SYSTEM_CHROME) ? { executablePath: SYSTEM_CHROME } : {}),
  })
  const page = await browser.newPage({ viewport: { width: 1800, height: 1100 } })
  page.setDefaultTimeout(15000)
  await page.goto(`${BASE}/`)
  await page.waitForLoadState('networkidle')
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill(PASSWORD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))

  let caseFetches = 0
  let completedCaseFetches = 0
  await page.route((url) => (
    decodeURIComponent(url.pathname) === `/api/cases/${CASE_ID}`
  ), async (route) => {
    caseFetches++
    const response = await route.fetch()
    const data = await response.json()
    const rows = Array.isArray(data.items) ? data.items : []
    Object.assign(data, {
      ai_state: 'running',
      ai_done: false,
      ai_finished_at: null,
      ai_progress: { total: rows.length, done: 0, error: 0, completed: 0 },
      items: rows.map((item, index) => ({
        ...item,
        retrieval_state: index === 0 ? 'searching' : 'pending',
      })),
    })
    await route.fulfill({ response, json: data })
    completedCaseFetches++
  })

  await page.goto(`${BASE}/#/case/${encodeURIComponent(CASE_ID)}`)
  await page.locator('.cw-analysis-stage').waitFor()
  assert.equal(await page.getByText('AI研判中', { exact: true }).count() >= 1, true, '应展示独立研判中状态')
  assert.equal(await page.getByText('研判确认', { exact: true }).count(), 0, '研判中不应展示确认工作台')
  assert.equal(await page.getByRole('button', { name: '确认结论' }).count(), 0, '研判中不应提供确认操作')
  assert.equal(await page.getByText('AI 检索依据', { exact: true }).count(), 0, '研判中不应展示证据采纳区')
  assert.equal(await page.getByText('已解析指代', { exact: false }).count(), 0, '不应向用户展示指代解析标记')
  assert.equal(await page.getByText('检索时结合上下文理解为', { exact: false }).count(), 0, '不应向用户展示内部检索上下文')

  const chips = page.locator('.cw2-chip')
  assert.ok(await chips.count() > 1, '研判中仍应保留细则页签')
  await chips.nth(1).click()
  await page.getByText('当前细则等待研判', { exact: true }).waitFor()

  for (let attempt = 0; attempt < 50 && completedCaseFetches < 2; attempt++) {
    await page.waitForTimeout(100)
  }
  assert.ok(caseFetches >= 2, '研判中办件应至少完成一次轮询刷新')
  assert.ok(completedCaseFetches >= 2, '轮询响应应完成并合并到页面')
  await page.waitForTimeout(100)
  assert.match(await page.locator('.cw2-chip.active').innerText(), /细则二/, '轮询刷新后应保持当前细则')

  await page.screenshot({ path: join(RESULTS, 'case-analysis-running-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  const mobileLayout = await page.locator('.cw-analysis-stage').evaluate((element) => ({
    clientWidth: element.clientWidth,
    scrollWidth: element.scrollWidth,
  }))
  assert.ok(
    mobileLayout.scrollWidth <= mobileLayout.clientWidth + 1,
    `移动端研判状态不应横向溢出: ${JSON.stringify(mobileLayout)}`,
  )
  await page.screenshot({ path: join(RESULTS, 'case-analysis-running-mobile.png'), fullPage: true })
  console.log('研判中仅展示处理状态，且轮询刷新不会重置当前细则')
} finally {
  if (browser) await browser.close()
  if (server) server.kill('SIGTERM')
  rmSync(databaseDir, { recursive: true, force: true })
}
