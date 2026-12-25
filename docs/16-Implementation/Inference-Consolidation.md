# 推理链与模型路由收敛（第四批）

## 目标

统一诊断与聊天的模型解析、知识检索和用量记账入口，消除同一请求内的重复检索与无意义辅助模型调用，并保证刷新后的诊断消息仍走诊断链路。

## 当前实现

- **统一模型解析**：会话、分析任务、标题生成、追问和用量归属通过 `resolve_user_chat_model` 与 `resolve_model_target` 解析真实配置；运行时不把历史 `mock` 会话当作可用模型，也不再硬编码 `deepseek`。`mock` 仅允许 pytest 或显式开发开关使用。
- **请求级检索记忆**：`ScopedResultMemo` 只在一个 pipeline run 或一次查询计划内生效，按规范化查询文本与 `page_size` 缓存成功结果；读写均深拷贝，加载异常不缓存，不跨请求或跨实例共享。
- **去除主链额外生成**：诊断聊天的主链不再调用二次追问 LLM 或旧的 DeepSeek 分析增强分支；必要性追问使用确定性规则，主回答由统一 Provider 完成。
- **标题与用量一致**：自动标题复用主回答已解析的 Provider；分析任务在一个 `usage_scope` 内合并 Provider 的真实重试用量，以 `scene="analysis"` 记入一条 token 用量记录；没有真实上报时不估算。
- **前端诊断语义**：刷新后依据持久化的 `analysis_id`/`log_id` 识别诊断消息，“重新生成”走异步诊断接口，编辑诊断消息时明确拒绝；并发重跑与停止操作不会让旧响应覆盖当前界面或落库。普通聊天仍走原有流式聊天。

主要模块：`backend/app/services/inference/`、`backend/app/services/knowledge/provider_registry.py`、`backend/app/services/diagnostics/`、`backend/app/services/chat/`、`apps/web/src/layouts/ChatLayout.vue`。

## 验证

- 后端：`1437 passed, 22 skipped`（仓库 `backend/.venv`，`pytest==8.3.3`）。
- 前端：`74` 个测试文件、`549` 个用例通过，`npx vue-tsc --noEmit` 通过，`npm run build` 通过。
- 容器：通过 `deploy/rebuild.ps1` 重建 backend/worker/beat/frontend；后端 `/health` 返回 `{"status":"ok"}`，ChatLayout 线上资源 SHA-256 与本地构建一致。

说明：自动化测试使用进程内 Mock 或测试替身验证契约；上线验证未使用真实计费模型发起付费请求。
