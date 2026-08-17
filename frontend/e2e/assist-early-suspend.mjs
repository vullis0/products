import { chromium } from 'playwright'
import { execFileSync, spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import http from 'node:http'

const ROOT = resolve(import.meta.dirname, '../..')
const PYTHON = process.env.YSGK_PYTHON || join(ROOT, '.venv/bin/python')
const PORT = 8878
const BASE = `http://127.0.0.1:${PORT}`
const SYSTEM_CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const RESULTS = join(import.meta.dirname, 'results')
const tempDir = mkdtempSync(join(tmpdir(), 'ysgk-assist-suspend-'))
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
    "first=c.execute(\"INSERT INTO orgs(name,type,duty,sort) VALUES('县自然资源和规划局','工作部门','负责自然资源事项。',900)\").lastrowid",
    "second=c.execute(\"INSERT INTO orgs(name,type,duty,sort) VALUES('县财政局','工作部门','负责财政事项。',901)\").lastrowid",
    "third=c.execute(\"INSERT INTO orgs(name,type,duty,sort) VALUES('罗阳镇人民政府','乡镇政府','负责属地事项。',902)\").lastrowid",
    "c.execute(\"INSERT INTO cases(id,applicant,content,composite,status) VALUES('UI-EARLY-ASSIST','测试申请人','申请公开测试信息',1,'办理中')\")",
    "advice=json.dumps({'assistApplied':True,'assistAssessment':{'target_agencies':[{'directory_org_id':first,'agency_name':'县自然资源和规划局'},{'directory_org_id':second,'agency_name':'县财政局'},{'directory_org_id':third,'agency_name':'罗阳镇人民政府'}]}},ensure_ascii=False)",
    "empty_advice=json.dumps({'assistApplied':True,'assistAssessment':{'target_agencies':[]}},ensure_ascii=False)",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,pre_letter,pre_letter_ok,advise_result,retrieval_state) VALUES('UI-EARLY-ASSIST',2,'2，需其他机关协查的信息','协助查询函',1,'assist',1,?,'done')\",(advice,))",
    "c.execute(\"INSERT INTO case_items(case_id,no,text,type,confirmed,pre_letter,pre_letter_ok,advise_result,retrieval_state) VALUES('UI-EARLY-ASSIST',5,'5,另一项需协查的信息','协助查询函',0,'assist',1,?,'done')\",(empty_advice,))",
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
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'], {
    origin: BASE,
  })
  await page.goto(`${BASE}/#/login`)
  await page.getByPlaceholder('请输入用户名').fill('admin')
  await page.getByPlaceholder('请输入密码').fill(process.env.YSGK_TEST_ADMIN_PASSWORD || 'admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForFunction(() => !location.hash.includes('/login'))

  await page.goto(`${BASE}/#/case/UI-EARLY-ASSIST`)
  await page.locator('.cw-actions').waitFor()
  const assistRow = page.locator('.cw-assist-target-row')
  const bulkTargets = '县自然资源和规划局、县财政局、罗阳镇人民政府'
  await assistRow.getByText(bulkTargets, { exact: true }).waitFor()
  await assistRow.getByRole('button', { name: '复制', exact: true }).click()
  const copiedTargets = await page.evaluate(() => navigator.clipboard.readText())
  if (copiedTargets !== bulkTargets) {
    throw new Error(`复制的协助单位格式不正确：${copiedTargets}`)
  }
  const preLetterRow = page.locator('.cw-verdict-pre')
  if (await preLetterRow.count()) {
    throw new Error('协助查询待发阶段不应重复显示前置函提示和撤销操作')
  }
  await assistRow.getByRole('button', { name: '修改', exact: true }).click()
  const targetDialog = page.getByRole('dialog', { name: '编辑协助查询单位' })
  await targetDialog.waitFor()
  const select = targetDialog.locator('.assist-target-select')
  await select.click()
  const selectedOptions = page.locator('.el-select-dropdown__item.is-selected')
  const selectedText = await selectedOptions.allInnerTexts()
  if (!selectedText.some((text) => text.includes('县自然资源和规划局'))
      || !selectedText.some((text) => text.includes('县财政局'))) {
    throw new Error(`推荐单位应同时自动填充：${selectedText.join('、')}`)
  }
  await page.keyboard.press('Escape')
  await targetDialog.getByRole('button', { name: '取消', exact: true }).click()
  await targetDialog.waitFor({ state: 'hidden' })

  await page.getByRole('button', { name: '细则二', exact: true }).click()
  await assistRow.getByText('待选择', { exact: true }).waitFor()
  await assistRow.getByRole('button', { name: '选择', exact: true }).click()
  await targetDialog.waitFor()
  await targetDialog.evaluate((dialog) => new Promise((resolveReady) => {
    const check = () => {
      if (Number.parseFloat(getComputedStyle(dialog).opacity || '1') >= 0.99) {
        resolveReady()
      } else {
        requestAnimationFrame(check)
      }
    }
    check()
  }))
  const customNameInput = select.locator('input[role="combobox"]').last()
  await customNameInput.evaluate((input) => new Promise((resolveReady) => {
    if (!input.disabled) {
      resolveReady()
      return
    }
    const observer = new MutationObserver(() => {
      if (!input.disabled) {
        observer.disconnect()
        resolveReady()
      }
    })
    observer.observe(input, { attributes: true, attributeFilter: ['disabled'] })
  }))
  await customNameInput.evaluate((input, text) => {
    const clipboard = new DataTransfer()
    clipboard.setData('text/plain', text)
    input.dispatchEvent(new ClipboardEvent('paste', {
      bubbles: true,
      cancelable: true,
      clipboardData: clipboard,
    }))
  }, bulkTargets)
  await page.screenshot({ path: join(RESULTS, 'assist-target-editor-desktop.png'), fullPage: true })
  const saveButton = targetDialog.getByRole('button', { name: '保存', exact: true })
  if (await saveButton.isDisabled()) throw new Error('批量粘贴后保存按钮仍处于禁用状态')
  const saveTargets = page.waitForResponse((response) => (
    response.request().method() === 'PUT'
      && response.url().endsWith('/api/cases/UI-EARLY-ASSIST/items/5/assist-targets')
  ))
  await saveButton.click()
  const saveTargetsResponse = await saveTargets
  if (!saveTargetsResponse.ok()) throw new Error('保存批量粘贴的协助单位失败')
  const savedTargets = (await saveTargetsResponse.json()).recommended_agencies
  const savedNames = savedTargets.map((target) => target.agency_name)
  if (JSON.stringify(savedNames) !== JSON.stringify(bulkTargets.split('、'))) {
    throw new Error(`批量粘贴未拆成三个单位：${savedNames.join('、')}`)
  }
  await assistRow.getByText(bulkTargets, {
    exact: true,
  }).waitFor()
  await targetDialog.waitFor({ state: 'hidden' })

  const action = page.locator('.cw-actions').getByRole('button', {
    name: '生成协助查询函并挂起',
  })
  await action.waitFor()
  await page.screenshot({ path: join(RESULTS, 'assist-consolidated-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  await action.waitFor()
  const actionLayout = await action.evaluate((element) => ({
    clientWidth: element.clientWidth,
    scrollWidth: element.scrollWidth,
  }))
  if (actionLayout.scrollWidth > actionLayout.clientWidth + 1) {
    throw new Error(`移动端操作按钮文字溢出：${JSON.stringify(actionLayout)}`)
  }
  await page.screenshot({ path: join(RESULTS, 'assist-consolidated-mobile.png'), fullPage: true })
  await page.setViewportSize({ width: 1440, height: 900 })

  const responsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && response.url().endsWith('/api/cases/UI-EARLY-ASSIST/external-feedback')
  ))
  await action.click()
  await page.getByRole('button', { name: '生成并挂起' }).click()
  const response = await responsePromise
  if (response.status() !== 200) {
    throw new Error(`转待外部反馈接口返回 ${response.status()}`)
  }
  const payload = await response.json()
  if (payload.assist_letter_count !== 1) {
    throw new Error(`同一组协助单位应只生成一份函，实际为 ${payload.assist_letter_count}`)
  }
  const letterDialog = page.getByRole('dialog', { name: '协助查询函', exact: true })
  await page.getByRole('dialog', { name: '生成协助查询函', exact: true }).waitFor({ state: 'hidden' })
  await letterDialog.waitFor()
  await letterDialog.evaluate((dialog) => new Promise((resolveReady) => {
    const check = () => {
      if (Number.parseFloat(getComputedStyle(dialog).opacity || '1') >= 0.99) resolveReady()
      else requestAnimationFrame(check)
    }
    check()
  }))
  if (await letterDialog.getByRole('tab').count() !== 1) {
    throw new Error('同一组协助单位生成后应只展示一份协助查询函')
  }
  await letterDialog.getByText(`${bulkTargets}：`, { exact: true }).waitFor()
  await letterDialog.getByText('1、需其他机关协查的信息；', { exact: true }).waitFor()
  await letterDialog.getByText('2、另一项需协查的信息。', { exact: true }).waitFor()
  const currentDownloadEvent = page.waitForEvent('download')
  await letterDialog.getByRole('button', { name: '下载当前', exact: true }).click()
  const currentDownload = await currentDownloadEvent
  if (currentDownload.suggestedFilename() !== `协助查询函-${bulkTargets}.docx`) {
    throw new Error(`单份协助查询函下载文件名不正确：${currentDownload.suggestedFilename()}`)
  }
  const allDownloadEvent = page.waitForEvent('download')
  await letterDialog.getByRole('button', { name: '全部下载', exact: true }).click()
  const allDownload = await allDownloadEvent
  if (allDownload.suggestedFilename() !== '协助查询函.zip') {
    throw new Error(`全部协助查询函下载文件名不正确：${allDownload.suggestedFilename()}`)
  }
  await page.screenshot({ path: join(RESULTS, 'assist-letters-generated-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: join(RESULTS, 'assist-letters-generated-mobile.png'), fullPage: true })
  await page.setViewportSize({ width: 1440, height: 900 })

  const editedTitle = '协助查询函（自然资源事项·已修改）'
  await letterDialog.locator('#assist-letter-title').fill(editedTitle)
  const updateLetter = page.waitForResponse((res) => (
    res.request().method() === 'PUT'
    && res.url().includes('/api/cases/UI-EARLY-ASSIST/assist-letters/')
  ))
  await letterDialog.getByRole('button', { name: '保存当前', exact: true }).click()
  if (!(await updateLetter).ok()) throw new Error('生成页面修改协助查询函失败')
  await letterDialog.getByRole('button', { name: '关闭', exact: true }).click()
  await letterDialog.waitFor({ state: 'hidden' })

  await page.goto(`${BASE}/#/list?tab=suspend`)
  const caseRow = page.locator('.el-table__row', { hasText: 'UI-EARLY-ASSIST' }).first()
  await caseRow.waitFor()
  const rowDownload = caseRow.getByRole('button', { name: '下载全部函件', exact: true })
  await rowDownload.waitFor()
  await page.waitForFunction(() => (
    !document.querySelector('.el-loading-mask') && !document.querySelector('.el-message')
  ))
  await page.screenshot({ path: join(RESULTS, 'assist-list-download-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  await rowDownload.waitFor()
  const rowDownloadLayout = await rowDownload.evaluate((element) => ({
    clientWidth: element.clientWidth,
    scrollWidth: element.scrollWidth,
  }))
  if (rowDownloadLayout.scrollWidth > rowDownloadLayout.clientWidth + 1) {
    throw new Error(`受理行下载按钮文字溢出：${JSON.stringify(rowDownloadLayout)}`)
  }
  await page.screenshot({ path: join(RESULTS, 'assist-list-download-mobile.png'), fullPage: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  const rowDownloadEvent = page.waitForEvent('download')
  await rowDownload.click()
  const rowArchive = await rowDownloadEvent
  if (rowArchive.suggestedFilename() !== '全部函件-UI-EARLY-ASSIST.zip') {
    throw new Error(`受理行全部函件下载文件名不正确：${rowArchive.suggestedFilename()}`)
  }
  await caseRow.getByRole('button', { name: '查看 1 份', exact: true }).click()
  await letterDialog.waitFor()
  if (await letterDialog.locator('#assist-letter-title').inputValue() !== editedTitle) {
    throw new Error('挂起列表未读取到修改后的协助查询函')
  }
  await letterDialog.getByRole('button', { name: '关闭', exact: true }).click()
  await letterDialog.waitFor({ state: 'hidden' })

  await caseRow.getByRole('button', { name: '查看', exact: true }).click()
  await page.waitForFunction(() => location.hash.includes('/case/UI-EARLY-ASSIST'))
  await page.getByText('协助查询函 1 份', { exact: true }).waitFor()
  await page.getByRole('button', { name: '查看并修改', exact: true }).click()
  await letterDialog.waitFor()
  if (await letterDialog.locator('#assist-letter-title').inputValue() !== editedTitle) {
    throw new Error('案件详情未读取到修改后的协助查询函')
  }
  process.stdout.write('PASS 生成后展示并可修改全部协助查询函，列表和详情均可复看\n')
} finally {
  await browser?.close()
  server?.kill('SIGTERM')
  rmSync(tempDir, { recursive: true, force: true })
}
