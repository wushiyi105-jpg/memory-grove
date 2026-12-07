# Memory Grove

给长期记忆加来源、有效期和冲突修订。事实不是一个永远正确的字符串，而是一条可解释、可替代、可过期的记录。

## 0.2.2 切片

- 记忆状态：`active / conflict / superseded / expired`
- 每条事实记录主题、事实、来源、有效期、替代 ID、冲突对象、检查项与备注
- 同主题不同事实自动进入冲突；冲突可同时指向多条记录，按目标逐条保留新/旧事实或撤回
- 创建替代、冲突解决、保留新/旧和撤回都在单事务内重新校验并提交全部相关记录
- 四项 AI 能力：判断、解释、生成、工具观察
- 观察工具：`list_conflicts`、`fact_detail`、`source_policy`、`finish`；观察按当前记忆主题收窄，工具结果决定下一步
- 模型模式：`local` 本地规则零外发；`byok` 使用用户自己的 OpenAI 兼容端点
- BYOK Key 使用 AES-GCM 加密保存；模型请求先预览，再逐次确认；确认时绑定整份记忆集、记忆版本、配置代际、Key 指纹与发送内容
- 预览、观察工具、确认摘要统一读取完整记忆集，不再被 UI 的 500 条列表上限截断；记忆集变化会拒绝工具执行与结果提交
- SQLite v1→v5 迁移、记录版本、每日预算、原子观察步骤、持久恢复链接
- 多页工作台：落地页、工作台、记忆列表/新建/详情/导出、AI 记录/运行、确认页、模型设置、帮助、健康检查
- 1280 / 768 / 390 / 360 响应式布局、键盘主流程与可见焦点

## 本地运行

```bash
python -m pip install -e ".[dev]"
python -m app.cli demo
python -m app.cli serve --port 8080
```

打开 <http://127.0.0.1:8080>。默认数据库为 `data/app.db`，可用 `--db` 或 `APP_DB` 指定。

## 测试

```bash
python -m pytest tests -q
python -m ruff check app tests scripts
```

浏览器证据（仅 CI / 合成模型，不使用真实 Key）：

```bash
python scripts/ui_evidence.py --out ui-evidence
```

## BYOK 说明

- 默认 `local`，不发起任何网络请求。
- 切到 `byok` 需要保存 API Key；Key 只在服务端解密，浏览器不读取已保存值。
- 每次模型请求都需要在确认页点击确认；观察的下一步会生成新的确认请求。
- 生产部署应通过 `MEMORY_GROVE_SECRET_KEY` 注入 32 字节主密钥；未设置时在数据目录生成密钥文件。

## 边界

- 不做多用户身份认证、权限隔离或篡改证明。
- 不验证外部来源真实性，只记录来源文本。
- 只验证键盘主流程与响应式布局，不做完整 WCAG 审计与屏幕阅读器测试。
- 不把模型输出自动写成新事实。
- 当前 0.2.2 自检通过不等于 Codex 审核通过。

作者：shiyi · GitHub @wushiyi105-jpg · 18384198104
