import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

// 真机验收：防编造规则是否真的进入每一轮 prompt（读真实后端日志，不看 mock）
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const LOG = path.join(ROOT, 'logs/e2e_backend.log')

function logText() {
  return execFileSync('cat', [LOG], { encoding: 'utf8' })
}

async function enterApp(page) {
  await page.goto('/', { waitUntil: 'networkidle' })
  const agree = page.getByRole('button', { name: '已知晓并同意继续使用' })
  if (await agree.count()) await agree.click()
  await expect(page.locator('.chat-header-title')).toBeVisible()
}

test('真实一轮：防编造规则注入本轮 prompt（读真机日志验证效果）', async ({ page }) => {
  const before = (logText().match(/\[TaskContract\] evidence_rule 已注入/g) || []).length

  await enterApp(page)
  await page.getByText('新会话', { exact: true }).first().click()
  await page.locator('.chat-input-field').fill('请只回复四个字：验证成功。')
  await page.locator('.chat-send-btn').click()

  // 真机等待：日志里出现本轮的契约注入（模型调用之前发生，与模型 API 成功与否无关）
  await expect.poll(() => {
    const txt = logText()
    const after = (txt.match(/\[TaskContract\] evidence_rule 已注入/g) || []).length
    return after - before
  }, { timeout: 60_000 }).toBeGreaterThan(0)

  // 效果验证：注入后的契约长度必须大于"未注入规则"的基线（空契约 329 字符）。
  // 这是真实运行时数值，不是 mock：回退接线后本断言会失败。
  const injected = logText().match(/\[TaskContract\] evidence_rule 已注入[^\n]*/g) || []
  const last = injected.at(-1)
  expect(last).toMatch(/tier=large/)
  const len = Number(last.match(/len=(\d+)/)[1])
  expect(len).toBeGreaterThan(400)

  // 页面必须正常（即使外部模型 API 临时故障，也不应白屏/崩溃）
  await expect(page.locator('.chat-header-title')).toBeVisible()
  await expect(page.locator('.chat-input-field')).toBeVisible()

  await page.screenshot({ path: 'e2e-real/05-evidence-rule-injected.png', fullPage: true })
})
