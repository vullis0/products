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
const PORT = 8880
const BASE = `http://127.0.0.1:${PORT}`
const CASE_ID = '泰依申〔2026〕330号'
const PASSWORD = process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin'
const SYSTEM_CHROME = process.env.PLAYWRIGHT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const databaseDir = mkdtempSync(join(tmpdir(), 'ysgk-item-reanalysis-'))
const env = {
  ...process.env,
  YSGK_DB_PATH: join(databaseDir, 'test.db'),
  AUTH_ENFORCE: '1',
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
  const initialAdvice = JSON.stringify({
    doc: '非公开类答复函',
    openType: '',
    suggest: '当前人工结论为不予公开。',
    confidence: 70,
    llm_live: false,
  })
  execFileSync(PYTHON, ['-c', [
    'import os',
    'from server import db',
    'conn=db.get_conn()',
    "org_id=conn.execute(\"SELECT org_id FROM users WHERE username='admin'\").fetchone()[0]",
    "conn.execute(\"INSERT INTO cases(id,applicant,content,composite,status,handler,ai_state,ai_done,org_id) VALUES(?,?,?,1,'办理中','系统管理员','done',1,?)\", (os.environ['CASE_ID'], '测试申请人', '申请公开四项政府信息', org_id))",
    "conn.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,retrieval_state) VALUES(?,1,'第一项申请信息','无法提供答复函',1,'done')\", (os.environ['CASE_ID'],))",
    "conn.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,retrieval_state) VALUES(?,2,'第二项申请信息','无法提供答复函',1,'done')\", (os.environ['CASE_ID'],))",
    "conn.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,retrieval_state) VALUES(?,3,'第三项申请信息','无法提供答复函',1,'done')\", (os.environ['CASE_ID'],))",
    "conn.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,retrieval_state,advise_result) VALUES(?,4,'第四项申请信息','非公开类答复函',0,'done',?)\", (os.environ['CASE_ID'], os.environ['ADVICE']))",
    'conn.commit()',
  ].join('; ')], {
    cwd: ROOT,
    env: { ...env, CASE_ID, ADVICE: initialAdvice },
    stdio: 'ignore',
  })
  server = spawn(
    PYTHON,
    ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(PORT)],
    { cwd: ROOT, env, stdio: 'ignore' },
  )
  let ready = false
  for (let attempt = 0; attempt < 60; attempt += 1) {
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
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  page.setDefaultTimeout(15_000)
  await page.goto(`${BASE}/`)
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill(PASSWORD)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))

  await page.route((url) => (
    decodeURIComponent(url.pathname) === `/api/cases/${CASE_ID}/items/4/advise`
  ), async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true,
        no: 4,
        hits: [],
        adopted: [],
        pre_letter: null,
        advise: {
          doc: '无法提供答复函',
          openType: '',
          qingxing: '信息不存在',
          qingxingCodes: ['WF1'],
          suggest: '两类材料均未命中，本机关无法提供所申请信息。',
          confidence: 82,
          llm_live: true,
          decisionStatus: 'ready',
        },
      }),
    })
  })

  await page.goto(`${BASE}/#/case/${encodeURIComponent(CASE_ID)}`)
  await page.getByRole('button', { name: /细则四/ }).click()
  const verdictColumn = page.locator('.cw-col-verdict')
  const rerunButton = verdictColumn.getByRole('button', { name: '重新研判', exact: true })
  await rerunButton.waitFor()
  await rerunButton.click()
  const confirmation = page.locator('.el-message-box', { hasText: '重新研判第4项' })
  await confirmation.getByRole('button', { name: '重新研判', exact: true }).click()
  await confirmation.waitFor({ state: 'hidden' })

  const adjustment = verdictColumn.locator('.cw-advise')
  assert.match(await verdictColumn.locator('.cw-verdict-now').innerText(), /不予公开/)
  await adjustment.getByText('调整说明', { exact: true }).waitFor()
  await adjustment.getByText(
    '研判结果已由「无法提供」调整为「不予公开」，后续处理以您确认的结果为准。',
    { exact: true },
  ).waitFor()

  await page.screenshot({ path: join(RESULTS, 'item-reanalysis-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  const adjustmentLayout = await adjustment.evaluate((element) => {
    return {
      clientWidth: element.clientWidth,
      scrollWidth: element.scrollWidth,
      sidebarWidth: document.querySelector('#primary-sidebar').getBoundingClientRect().width,
    }
  })
  await page.screenshot({ path: join(RESULTS, 'item-reanalysis-mobile.png'), fullPage: true })
  assert.ok(adjustmentLayout.sidebarWidth <= 59, `移动端侧栏应收窄到 58px: ${JSON.stringify(adjustmentLayout)}`)
  assert.ok(
    adjustmentLayout.scrollWidth <= adjustmentLayout.clientWidth + 1,
    `移动端调整说明不应横向溢出: ${JSON.stringify(adjustmentLayout)}`,
  )

  await page.setViewportSize({ width: 1440, height: 960 })
  const itemConfirmed = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && decodeURIComponent(new URL(response.url()).pathname) === `/api/cases/${CASE_ID}/items/4/confirm`
  ))
  await verdictColumn.getByRole('button', { name: '确认结论', exact: true }).click()
  assert.equal((await itemConfirmed).ok(), true, '第4项确认接口应成功')
  assert.equal(await rerunButton.isDisabled(), true, '已复核细则必须先取消确认才能重新研判')
  console.log('单细则可重新研判，人工结论保留且已复核状态会阻止重跑')
} finally {
  if (browser) await browser.close().catch(() => {})
  if (server) {
    server.kill('SIGTERM')
    await new Promise((resolveWait) => setTimeout(resolveWait, 1000))
    server.kill('SIGKILL')
  }
  rmSync(databaseDir, { recursive: true, force: true })
}
