import { chromium } from 'playwright'
import { execFileSync, spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import http from 'node:http'

const ROOT = resolve(import.meta.dirname, '../..')
const PYTHON = process.env.YSGK_PYTHON || join(ROOT, '.venv/bin/python')
const PORT = 8879
const BASE = `http://127.0.0.1:${PORT}`
const SYSTEM_CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const RESULTS = join(import.meta.dirname, 'results')
const tempDir = mkdtempSync(join(tmpdir(), 'ysgk-assist-history-'))
const env = {
  ...process.env,
  YSGK_DB_PATH: join(tempDir, 'ui.db'),
  AUTH_ENFORCE: '1',
  CASE_ANALYSIS_AUTOSTART: '0',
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
    'import json',
    'from server import db',
    'c=db.get_conn()',
    "c.execute(\"INSERT INTO cases(id,applicant,content,composite,status) VALUES('UI-ASSIST-HISTORY','测试申请人','申请公开测试信息',1,'办理中')\")",
    "advice=json.dumps({'doc':'公开类答复函','openType':'予以公开','assistApplied':True,'assistAssessment':{'target_agencies':[{'directory_org_id':22,'agency_name':'县自然资源和规划局'},{'directory_org_id':16,'agency_name':'县科学技术局'}]}},ensure_ascii=False)",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,type,open_type,qingxing_code,reason,confirmed,pre_letter,pre_letter_ok,pre_letter_sent,advise_result,retrieval_state) VALUES('UI-ASSIST-HISTORY',1,'需要其他机关协查的信息','公开类答复函','予以公开','GK2','予以公开',1,'assist',1,1,?,'done')\",(advice,))",
    'c.commit()',
  ].join('; ')], { cwd: ROOT, env, stdio: 'ignore' })

  server = spawn(
    PYTHON,
    ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(PORT)],
    { cwd: ROOT, env, stdio: 'ignore' },
  )
  for (let attempt = 0; attempt < 60 && !(await ping()); attempt += 1) {
    await new Promise((resolveWait) => setTimeout(resolveWait, 250))
  }
  if (!(await ping())) throw new Error('隔离服务未就绪')

  browser = await chromium.launch({
    headless: true,
    ...(existsSync(SYSTEM_CHROME) ? { executablePath: SYSTEM_CHROME } : {}),
  })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(15000)
  await page.goto(`${BASE}/#/login`)
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill(process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))

  await page.goto(`${BASE}/#/case/UI-ASSIST-HISTORY`)
  await page.getByText('可以公开 · 予以公开', { exact: true }).waitFor()
  if (await page.locator('.cw-assist-target-row').count()) {
    throw new Error('公开结论下仍把协助单位显示为当前结论内容')
  }
  if (await page.locator('.cw-fix').count()) {
    throw new Error('协查待回复期间不应允许继续修改最终结论')
  }
  const history = page.locator('.cw-assist-history')
  await history.getByText('历史协查记录', { exact: true }).waitFor()
  await history.getByText('《协助查询函》已发出 · 待外部回复', { exact: true }).waitFor()
  await history.getByText('县自然资源和规划局、县科学技术局', { exact: true }).waitFor()
  await page.screenshot({ path: join(RESULTS, 'assist-history-state.png'), fullPage: true })
  process.stdout.write('PASS 公开结论与历史协查记录已分开展示\n')
} finally {
  await browser?.close()
  server?.kill('SIGTERM')
  rmSync(tempDir, { recursive: true, force: true })
}
