import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

// ── 真机交叉校验：直接从真实 SQLite 读取真值，不与任何 mock 比较 ──────────
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const PY = path.join(ROOT, '.venv311/bin/python')
const DB = path.join(ROOT, 'data/memory.db')
const TITLE = '调用一次专家看看是否正常'

function dbTruth(sql) {
  return execFileSync(PY, [
    '-c',
    `import sqlite3,json,sys;c=sqlite3.connect(${JSON.stringify(DB)});c.row_factory=sqlite3.Row;print(json.dumps(dict(c.execute(${JSON.stringify(sql)}).fetchone() or {}),ensure_ascii=False))`,
  ], { encoding: 'utf8' }).trim()
}

async function enterApp(page) {
  await page.goto('/', { waitUntil: 'networkidle' })
  const agree = page.getByRole('button', { name: '已知晓并同意继续使用' })
  if (await agree.count()) await agree.click()
  await expect(page.locator('.chat-header-title')).toBeVisible()
}

test('真实会话：预览条数与消息内容逐字对应 SQLite 真值', async ({ page }) => {
  const truth = JSON.parse(dbTruth(
    `select session_id,(select count(*) from chat_messages m where m.session_id=s.session_id and m.role in ('user','assistant','system') and length(m.content)>0) as dialog,(select json_group_array(content) from (select content from chat_messages m where m.session_id=s.session_id and m.role='user' and length(m.content)>0)) as user_contents from chat_sessions s where s.title='${TITLE}'`
  ))
  expect(truth.dialog).toBeGreaterThan(5)
  const realUserContents = JSON.parse(truth.user_contents)
  expect(realUserContents.length).toBeGreaterThan(0)

  await enterApp(page)
  await page.locator('.session-title', { hasText: TITLE }).first().click()
  await expect(page.locator('.chat-header-title')).toHaveText(TITLE)

  const errors = []
  page.on('pageerror', e => errors.push(String(e)))
  await page.locator('.chat-header-right button[title="上下文容量与预览"]').click()
  const panel = page.locator('.context-panel')
  await expect(panel).toBeVisible()
  await expect.poll(() => panel.locator('.ctx-msg').count()).toBeGreaterThanOrEqual(truth.dialog)
  await expect(panel.locator('.ctx-meta').first()).not.toHaveText(/当前 0 \/ 窗口/)

  const panelText = await panel.innerText()
  expect(panelText).toContain(`注入历史 ${truth.dialog} / 共 ${truth.dialog} 条`)
  const tokenLine = panelText.match(/预估请求 ([\d,]+) tokens/)
  expect(tokenLine).toBeTruthy()
  expect(Number(tokenLine[1].replace(/,/g, ''))).toBeGreaterThan(100)

  // 展开第一条真实历史 user 消息，逐字比对 DB 内容（不是断言 exists()）
  const userHead = panel.locator('.ctx-msg .ctx-msg-head').filter({ has: page.locator('.ctx-role.role-user') }).first()
  await userHead.click()
  const body = await userHead.locator('xpath=following-sibling::pre').innerText()
  expect(realUserContents.map((c) => c.trim())).toContain(body.trim())
  expect(errors).toEqual([])

  await page.screenshot({ path: 'e2e-real/03-context-preview-real.png', fullPage: true })
})

test('真实发送一轮：system 快照来自真实请求、历史条数真实增长', async ({ page }) => {
  await enterApp(page)
  await page.getByText('新会话', { exact: true }).first().click()
  await page.locator('.chat-input-field').fill('请只回复四个字：测试成功。')
  await page.locator('.chat-send-btn').click()

  // 真模型调用 + 真 WS：等真实助手回复落位（不是等某个 mock 标志）
  await expect(page.locator('.message.user').last()).toContainText('测试成功', { timeout: 150_000 })
  await expect(page.locator('.message.ai').last()).toContainText('测试成功', { timeout: 150_000 })
  await expect(page.locator('.chat-ctx-chip')).toBeVisible({ timeout: 150_000 })
  // 真实等待效果：容量条从回合开始时的 0% 变为实际占用，而不是一出现就断言
  await expect.poll(async () => {
    const txt = await page.locator('.chat-ctx-chip').innerText()
    return Number(txt.replace(/[^\d]/g, ''))
  }, { timeout: 150_000 }).toBeGreaterThan(0)

  await page.locator('.chat-header-right button[title="上下文容量与预览"]').click()
  const panel = page.locator('.context-panel')
  await expect(panel).toBeVisible()
  await expect.poll(() => panel.locator('.ctx-msg').count()).toBeGreaterThanOrEqual(3)

  // 等预览反映刚落库的 user + assistant 两条，而不是一打开就断言
  await expect.poll(async () => {
    const m = (await panel.innerText()).match(/注入历史 (\d+) \/ 共 (\d+) 条/)
    return m ? Number(m[1]) : 0
  }, { timeout: 30_000 }).toBeGreaterThanOrEqual(2)

  const text = await panel.innerText()
  expect(text).toContain('system 提示词取自上一轮真实请求')
  const tokens = Number((text.match(/预估请求 ([\d,]+) tokens/) || [])[1]?.replace(/,/g, '') || 0)
  expect(tokens).toBeGreaterThan(100)

  // 真值复核：新会话确实落库了 user + assistant
  const truth = JSON.parse(dbTruth(
    `select (select count(*) from chat_messages m where m.session_id=s.session_id and m.role in ('user','assistant') and length(m.content)>0) as dialog from chat_sessions s order by s.created_at desc limit 1`
  ))
  expect(truth.dialog).toBeGreaterThanOrEqual(2)

  await page.screenshot({ path: 'e2e-real/04-context-after-real-turn.png', fullPage: true })
})
