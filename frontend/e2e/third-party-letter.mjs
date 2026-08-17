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
const tempDir = mkdtempSync(join(tmpdir(), 'ysgk-third-party-'))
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
    'from server import db',
    'c=db.get_conn()',
    "org=c.execute(\"SELECT org_id FROM users WHERE username='admin'\").fetchone()[0]",
    "c.execute(\"UPDATE orgs SET document_name='泰顺县人民政府办公室',address='泰顺县罗阳镇行政中心' WHERE id=?\",(org,))",
    "c.execute(\"INSERT INTO cases(id,applicant,content,application_statement,supplemental_purpose,channel,recv_date,composite,status,org_id) VALUES('UI-THIRD-PARTY','测试申请人','申请公开青云项目材料','申请公开青云项目立项批复、用地红线图和验收报告','用于核实青云项目建设程序','网上申请','2026-07-20',1,'办理中',?)\",(org,))",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,pre_letter,pre_letter_ok,retrieval_state) VALUES('UI-THIRD-PARTY',1,'青云项目立项批复','第三方征求意见',1,'thirdparty',1,'done')\")",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,type,open_type,confirmed,retrieval_state) VALUES('UI-THIRD-PARTY',2,'青云项目用地红线图','公开类答复函','予以公开',1,'done')\")",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,retrieval_state) VALUES('UI-THIRD-PARTY',3,'青云项目验收报告','无法提供答复函',1,'done')\")",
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

  await page.goto(`${BASE}/#/case/UI-THIRD-PARTY`)
  await page.locator('.cw-actions').waitFor()
  if (await page.locator('.cw-verdict-pre').count()) {
    throw new Error('第三方意见函待生成阶段不应显示逐项确认或生成操作')
  }
  for (const label of ['确认', '不涉及', '生成函']) {
    if (await page.getByRole('button', { name: label, exact: true }).count()) {
      throw new Error(`第三方结论卡不应出现“${label}”按钮`)
    }
  }

  const action = page.locator('.cw-actions').getByRole('button', {
    name: '编辑征求第三方意见函',
    exact: true,
  })
  await action.click()
  const letterDialog = page.getByRole('dialog', { name: '征求第三方意见函', exact: true })
  await letterDialog.waitFor()
  await letterDialog.evaluate((dialog) => new Promise((resolveReady) => {
    const check = () => {
      if (Number.parseFloat(getComputedStyle(dialog).opacity || '1') >= 0.99) resolveReady()
      else requestAnimationFrame(check)
    }
    check()
  }))
  await letterDialog.getByText('用于核实青云项目建设程序', { exact: false }).waitFor()
  await letterDialog.getByText('申请公开青云项目立项批复、用地红线图和验收报告', { exact: false }).waitFor()
  const paper = letterDialog.locator('.third-party-paper')
  await paper.locator('.third-party-paragraph').last().evaluate((paragraph) => {
    paragraph.innerHTML = paragraph.innerHTML.replace('请及时反馈', '请书面及时反馈')
    paragraph.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }))
  })
  await page.locator('.el-message').waitFor({ state: 'hidden' })
  await page.screenshot({ path: join(RESULTS, 'third-party-letter-draft-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  const dialogLayout = await letterDialog.evaluate((element) => ({
    clientWidth: element.clientWidth,
    scrollWidth: element.scrollWidth,
  }))
  if (dialogLayout.scrollWidth > dialogLayout.clientWidth + 1) {
    throw new Error(`移动端第三方函弹窗横向溢出：${JSON.stringify(dialogLayout)}`)
  }
  await page.screenshot({ path: join(RESULTS, 'third-party-letter-draft-mobile.png'), fullPage: true })
  await page.setViewportSize({ width: 1440, height: 900 })

  await letterDialog.getByRole('button', { name: '生成并挂起', exact: true }).click()
  const recipientDialog = page.getByRole('dialog', { name: '填写第三方信息', exact: true })
  await recipientDialog.waitFor()
  await recipientDialog.getByText('单位', { exact: true }).click()
  await recipientDialog.getByPlaceholder('请输入第三方单位全称').fill('青云建设有限公司')
  const generateResponse = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && response.url().endsWith('/api/cases/UI-THIRD-PARTY/external-feedback')
  ))
  await recipientDialog.getByRole('button', { name: '确认生成', exact: true }).click()
  const response = await generateResponse
  if (!response.ok()) throw new Error(`生成第三方意见函接口返回 ${response.status()}`)
  const payload = await response.json()
  if (payload.third_party_letter?.recipient_type !== '单位') {
    throw new Error('第三方单位类型未正确持久化')
  }
  await recipientDialog.waitFor({ state: 'hidden' })
  await letterDialog.getByText('青云建设有限公司：', { exact: true }).waitFor()
  await letterDialog.getByText('涉及单位的合法权益', { exact: false }).waitFor()
  await letterDialog.getByText('请书面及时反馈', { exact: false }).waitFor()

  const downloadEvent = page.waitForEvent('download')
  await letterDialog.getByRole('button', { name: '下载 Word', exact: true }).click()
  const download = await downloadEvent
  if (download.suggestedFilename() !== '征求第三方意见函-青云建设有限公司.docx') {
    throw new Error(`第三方函下载文件名不正确：${download.suggestedFilename()}`)
  }
  await letterDialog.getByRole('button', { name: '关闭', exact: true }).click()
  await letterDialog.waitFor({ state: 'hidden' })

  await page.goto(`${BASE}/#/list?tab=suspend`)
  const caseRow = page.locator('.el-table__row', { hasText: 'UI-THIRD-PARTY' }).first()
  await caseRow.waitFor()
  if (await caseRow.getByRole('button', { name: '下载全部函件', exact: true }).count() !== 1) {
    throw new Error('第三方意见函受理行缺少“下载全部函件”按钮')
  }
  await page.screenshot({ path: join(RESULTS, 'third-party-list-download-desktop.png'), fullPage: true })
  const rowDownloadEvent = page.waitForEvent('download')
  await caseRow.getByRole('button', { name: '下载全部函件', exact: true }).click()
  const rowDownload = await rowDownloadEvent
  if (rowDownload.suggestedFilename() !== '全部函件-UI-THIRD-PARTY.zip') {
    throw new Error(`第三方受理全部函件下载文件名不正确：${rowDownload.suggestedFilename()}`)
  }
  await caseRow.getByRole('button', { name: '查看函件', exact: true }).click()
  await letterDialog.waitFor()
  await letterDialog.getByText('请书面及时反馈', { exact: false }).waitFor()
  await letterDialog.getByText('青云建设有限公司', { exact: true }).waitFor()
  process.stdout.write('PASS 第三方意见函可整件编辑、填写收件人、挂起并在列表复看\n')
} finally {
  await browser?.close()
  server?.kill('SIGTERM')
  rmSync(tempDir, { recursive: true, force: true })
}
