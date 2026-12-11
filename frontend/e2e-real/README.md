# 真实端到端验证（零 mock）

与 `src/**/*.spec.js` 的 jsdom/mock 测试不同，这里跑的是**真实环境**：

- 真实后端：`.venv311/bin/python main.py`（`:8080`）
- 真实 SQLite：`data/memory.db`（断言直接从库里读真值比对）
- 真实前端：`npx vite --host 127.0.0.1 --port 5173`
- 真实 Chromium + 真实模型调用（OpenRouter / deepseek-flash）

## 运行

```bash
# 两个终端
cd ai_backend && .venv311/bin/python main.py
cd ai_backend/frontend && npx vite --host 127.0.0.1 --port 5173

# 第三个终端
cd ai_backend/frontend && npx playwright test -c playwright.real.config.js
```

## 覆盖

1. `真实会话`：用库里已有会话，断言预览的历史条数 == DB 中真实对话行数，
   并展开一条消息**逐字比对** DB 原文（不是只断言 `exists()`）。
2. `真实发送一轮`：在 UI 真发一条消息，等真模型返回，断言容量条从 0% 变为实际值、
   `system` 提示词来源变成「取自真实请求」、历史条数随落库增长。

截图 `03-*.png` / `04-*.png` 是实际运行产物，可直接查看视觉效果。

## 真机发现并已修复的问题

- 回合末 runner 销毁后 `contextPressure.tokens` 归零 → 前端容量条空闲时永远 0%；
  现用本轮心跳值兜底，并在 `done` 后 REST 重读投影。
- token 估算只取每条前 500 字符、且漏算结构化历史 → 占用严重低估。

方法论与完整复盘见 [`docs/bugfixes/09-process-docs.md` §145](../../docs/bugfixes/09-process-docs.md)（真机验收）与 §146（死代码清理、循环设计复盘）；英文版见 `09-process-docs.en.md`。
