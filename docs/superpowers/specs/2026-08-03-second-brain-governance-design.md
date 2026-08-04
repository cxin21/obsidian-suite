# obsidian-suite：第二大脑治理内核设计

> 状态：设计已获用户确认（2026-08-03）
> 范围：基于 obsidian-suite v0.2，使 Vault 严格遵守 FILE-ROUTING-GUIDE 与 FILE-CONTENT-SPEC，并形成可检索、可复用、可保鲜、可回滚的第二大脑闭环。
> 实施状态：本文只定义设计，不授权写实现代码。

## 1. 背景与现状

当前系统已经具备三项基础能力：

1. Vault 内有两份治理文档：
   - docs/FILE-ROUTING-GUIDE.md：owner、生命周期、置信度、目录归属、特殊目录豁免和“永不入 Vault”的操作类内容边界。
   - docs/FILE-CONTENT-SPEC.md：title/created/status/okm/kind/tags、valid_until、正文、链接和生命周期约束。
2. obsidian-suite v0.2 有写入门禁、skill marker、状态日志、Inbox 提示和 Stop 报告。
3. Vault 已建立 index.md、主题 MOC、双向回链、事务备份和审计流程。

但 v0.2 仍主要解决“能否写入”和“是否有基本 frontmatter”，没有完整保证：

- 路由规则与插件执行逻辑不漂移；
- 正式目录的移动、归档、补链具有权限范围和事务边界；
- Agent 在回答任务前主动检索正确的 canonical note；
- dated 知识在过期、取代或冲突时被发现；
- 四象限交互协议能稳定转化为执行、提问、补充和实验动作。

## 2. 目标与非目标

### 2.1 目标

- 将治理文档变成可验证、可审计的执行契约。
- 让新信息经过 capture → classify → validate → link → recall → freshness 的闭环。
- 保持 advisory 默认：语义判断生成计划，正式目录变更须接受后执行。
- 所有正式变更具备字节级备份、SHA-256、manifest 和精确回滚。
- 使“第二大脑”以任务召回效果而非笔记数量衡量。
- 兼容 Claude Code 与 Codex：共享政策和事务内核，宿主 hook 负责适配。

### 2.2 非目标

- 不自动删除、无审批合并或无审批归档。
- 不把四象限写成新的普通笔记类型或 PARA 目录。
- 不把临时调试、测试证据、CI 日志和一次性计划伪装成知识卡片。
- 不引入必须依赖云端 embedding、远程数据库或常驻 daemon 的架构。
- 不在本阶段建立 UI；优先复用 Markdown、MOC、index、hook 和 CLI/skill。

## 3. 第一性原理

### 3.1 严格保证的边界

能够机械验证的规则必须由程序拒绝不合规输入：

- Vault 路径边界和跨 Vault 越界；
- owner/area 是否来自受控词表；
- frontmatter 必填字段、枚举和交叉约束；
- 机制目录豁免；
- 知识层禁止 change/evidence/log；
- kind: plan 的允许路径；
- okm: dated 的绝对 valid_until；
- 归档路径和 status 一致；
- 事务是否拥有 manifest、备份、前后哈希和回滚能力。

不能机械证明的规则必须保持 advisory：

- 语义 owner 是否正确；
- backlink 是否真正有用；
- 哪个结论更可信；
- 外部事实是否仍然真实；
- 一篇笔记是否值得长期沉淀。

插件应承诺“硬规则不放行、软判断给建议、高风险动作等接受”，不承诺自动理解真理。

### 3.2 四象限是交互协议

四象限描述的是当前任务的认知状态，不是笔记 schema：

| 象限 | 定义 | Agent 动作 | Vault 动作 |
|---|---|---|---|
| 共同已知 | 目标、背景和交付标准都明确 | 直接执行，不重复询问 | 复用已有知识，避免重复建卡 |
| 我的未知 | 用户知道但 Agent 不知道 | 只问会改变结果的问题，最多 3 个 | owner/边界不确定时留 pending_review，不猜路径 |
| 你的未知 | Agent 已知但用户未必知道 | 主动补充背景、风险、替代方案和取舍 | 先在回答中补充；用户确认后再沉淀 |
| 共同未知 | 现有信息无法确定 | 转成假设和最小实验 | 证据留项目 git/test-report，验证后提炼知识 |

四象限状态放在会话事件和事务 manifest 中，不污染普通笔记 frontmatter。

## 4. 治理政策模型

### 4.1 三层关系

治理层由三种表示组成：

1. FILE-ROUTING-GUIDE.md、FILE-CONTENT-SPEC.md、area-registry.md：面向人的规范和解释。
2. docs/vault-policy.yaml：面向程序的执行投影，定义路由、schema、豁免、生命周期和链接门槛。
3. policy_sync 测试：验证 Markdown 规范、YAML 投影和插件实现没有漂移。

Markdown 仍是人类治理契约；YAML 是唯一允许插件直接读取的执行格式。任何只改 YAML、不更新 Markdown 的变更都视为不完整变更，CI/本地验证必须失败。

### 4.2 vault-policy.yaml 最小模型

~~~yaml
version: 1
source_documents:
  routing: docs/FILE-ROUTING-GUIDE.md
  content: docs/FILE-CONTENT-SPEC.md
  areas: docs/area-registry.md
paths:
  inbox: 00-Inbox/unprocessed
  pending_review: 00-Inbox/pending_review
  processed: 00-Inbox/processed
  projects: 10-Projects/{owner}
  areas: 20-Areas/{area}
  resources: 30-Resources/{kind}
  archive: 40-Archive
  mocs: 90-MOCs
  templates: 99-Templates
enums:
  status: [draft, active, archived]
  okm: [timeless, dated, pointer]
  kind: [knowledge, decision, pointer, plan]
constraints:
  title_max_length: 20
  tags_min: 3
  tags_max: 5
  dated_requires: valid_until
  pointer_requires_body_wikilink: true
  archived_requires_path: 40-Archive/
  plan_allowed_paths: [40-Archive/plans/, .superpowers/]
exceptions:
  - docs/
  - index.md
  - log.md
  - README.md
  - 50-Daily/
  - 90-MOCs/
  - 99-Templates/
linking:
  max_suggestions: 5
  moc_threshold: 5
  direct_apply: false
~~~

### 4.3 固定校验优先级

每次路由或维护按以下顺序执行，避免用路径掩盖内容错误：

机制豁免 → owner/路径 → kind/okm/status → 建议字段 → 链接质量 → freshness → 用户接受

## 5. 插件架构

### 5.1 三类能力

- capture：只负责安全接收新信息，默认写 00-Inbox/unprocessed/。
- maintain：只按 manifest 执行分类、移动、frontmatter、backlink、MOC、supersedes 和归档。
- recall：只读检索 index、MOC、正式知识和必要的归档，向当前任务提供上下文。

### 5.2 共享内核

建议在 obsidian-suite 中新增独立的治理内核模块，避免把策略散落在 hook：

- policy_loader：加载并校验 vault-policy.yaml，检查 source document 版本/哈希。
- validator：解析 frontmatter、路径、枚举、交叉约束和链接。
- router：根据 owner、intent、lifecycle、confidence 生成路由结论。
- planner：生成 move/edit/link/supersede/archive 计划，不直接写正式目录。
- transaction：执行备份、manifest、SHA-256、apply、verify、rollback。
- recall_index：索引 owner、MOC、标签、链接、有效期和来源。
- freshness：发现到期、缺失有效期、取代链断裂和冲突。

### 5.3 宿主适配

Claude Code 和 Codex 只提供事件适配：

- PreToolUse：权限与能力范围门禁；
- UserPromptSubmit：写作/召回/审查意图提示；
- PostToolUse：记录事件，不执行隐式重排；
- Stop：生成会话报告和 advisory 审计；
- 共享治理内核不依赖某一宿主的 hook JSON 细节。

## 6. 状态机与能力边界

### 6.1 笔记生命周期

unprocessed → pending_review → active → stale/superseded → archived

状态变化必须由 policy 和 manifest 解释；到期不自动续期，必须选择刷新、取代或归档。

### 6.2 事务生命周期

proposed → accepted → applied → verified

失败进入 rollback_required，回滚成功后标记 rolled_back。manifest 保存：

- policy 版本；
- 四象限状态；
- 目标路径；
- before/after SHA-256；
- 操作原因和 confidence；
- 用户接受记录；
- verify 结果。

### 6.3 能力范围 marker

当前 v0.2 的“TTL 内批量写入”范围过宽，升级为能力范围：

- writing：只允许创建 Inbox 笔记。
- lifecycle：只允许执行已接受的分类/归档 manifest。
- link：只允许执行已接受的 backlink/MOC manifest。
- rollback：只允许按 manifest 恢复。

普通 Edit/Write 不因存在通用 marker 而获得正式目录全权限。

## 7. 第二大脑使用回路

### 7.1 Recall 优先

回答涉及项目、决策、规范、工具或既有方案的任务时，先执行只读 recall：

1. 从任务提取 owner/project/intent/keywords/deadline。
2. 查 index.md 和相关 MOC。
3. 读取最多 3–8 篇正式知识。
4. 必要时再查归档或跨主题引用。
5. 输出 Canonical / Related / Freshness / Conflict / Gap 五段上下文。

召回排序优先级：

owner/path → explicit wikilink → kind/intent → source/confidence → freshness → lexical match

### 7.2 链接与 MOC

- link skill 每篇最多提供 5 条建议，并输出匹配理由。
- owner 聚类达到 5 篇后才进入 MOC 候选；人工确认主题边界后生成最小 MOC。
- owner MOC 成员和跨主题引用分开表达，不把小项目强行塞入主题 MOC。
- 版本取代必须使用 supersedes/superseded_by，不能用普通 backlink 伪装更新。
- 默认不直接改 Vault；用户接受后生成 link/MOC manifest。

### 7.3 Freshness 与冲突

- dated：到期前 30/14/3 天分级提醒。
- 到期后生成刷新、取代、归档三选一计划。
- decision：检查是否存在更新决策或 superseded_by。
- timeless：不自动判过期；外部工具/规范仍可提示人工复核。
- 冲突不自动合并，生成 conflict-review 计划，列出来源、日期、置信度和主次建议。

## 8. 事件与错误处理

事件写入插件状态目录，不污染正文：

~~~json
{
  "event": "note.captured",
  "path": "00-Inbox/unprocessed/2026-08-03-example.md",
  "quadrant": "shared_unknown",
  "policy_version": 1,
  "confidence": 0.62,
  "next_action": "pending_review",
  "degraded": false
}
~~~

错误策略：

- 非 Vault 路径：正常放行。
- Inbox 捕获：policy 暂时不可用时可降级写入，但必须记录 degraded=true，后续进入 pending review。
- 正式目录维护：policy、manifest 或备份缺失时拒绝执行。
- 语义判断失败：只生成建议，不移动、合并或归档。
- 用户明确绕过：允许一次，记录理由、目标和风险，并进入报告。

## 9. 测试与验收

### 9.1 测试分层

1. policy loader：版本、来源、哈希、枚举、豁免和漂移。
2. validator/router：frontmatter、路径、area、confidence 和四象限动作。
3. state/capability：marker、TTL、能力范围、并发、损坏状态。
4. hook fixtures：无权限拒绝、正确能力放行、跨 Vault 拒绝、路径穿越拒绝、bypass 记录。
5. temporary vault：dry-run → apply → verify → rollback，要求 SHA-256 精确恢复。
6. read-only real-vault audit：硬错误、过期、孤立、缺失链接、MOC 一致性。
7. adversarial：伪造 marker、旧 manifest、符号链接/junction、policy 损坏、并发事务和断裂 supersedes 链。

### 9.2 生产门槛

必须为零：

- 知识层硬 schema 错误；
- policy/Markdown/plugin 漂移；
- 未接受的正式目录写入；
- 缺失索引链接；
- 无 manifest 的移动/归档；
- 回滚后 SHA-256 不一致；
- 跨 Vault 越界写入；
- 未记录的 bypass。

质量目标：

- 路由 golden set 准确率 ≥95%；
- backlink 建议精确率 ≥85%；
- dated 过期识别召回率 ≥95%；
- Top-3 recall 命中 canonical note ≥90%；
- 每个自动动作均可在一个事务内回滚。

## 10. 分阶段边界

### Phase 0：契约固化

- 定义 vault-policy.yaml；
- 建立 30–50 条真实 Vault golden cases；
- 只增加测试和只读审计，不改变现有写入行为。

### Phase 1：治理内核

- policy loader/validator；
- route/propose/apply/verify/rollback；
- 能力范围 marker；
- Markdown 与 policy 一致性测试；
- 收窄 v0.2 的宽 TTL marker。

### Phase 2：第二大脑回路

- recall skill；
- link scorer、MOC 增量维护和冲突检测；
- freshness/supersedes 审查报告；
- 默认 advisory，不自动合并、删除、归档。

### Phase 3：可选自主化

只有 Phase 1/2 连续运行且达到门槛后，才考虑自动归档、自动刷新和低风险批处理。全局开关默认关闭，任何自动动作仍需要事务和回滚。

## 11. 风险与取舍

| 风险 | 处理 |
|---|---|
| Markdown 与 policy 漂移 | 同事务更新 + policy_sync 测试 + 版本/哈希 |
| 语义分类误判 | confidence 分层 + pending_review + 人工接受 |
| 链接数量膨胀 | 每篇最多 5 条建议，MOC 需达到阈值 |
| stale 知识误用 | recall 必须返回 freshness 和 supersedes |
| hook 阻塞工作 | Inbox 降级路径；正式维护 fail-closed；显式 bypass 留审计 |
| 自动化污染 Vault | 事件写外部状态目录，正文只存可复用结论 |
| 过早引入 embedding/UI | 先用 index/MOC/全文和可测 golden set，延后高成本能力 |

## 12. 验收后的使用契约

每次涉及既有项目、规则、工具或决策的任务，Agent 必须：

1. 先 recall 相关 index/MOC/正式笔记；
2. 判断四象限；
3. 只在必要时提问；
4. 给出来源、时效和冲突提示；
5. 需要沉淀时先 capture，再按 policy route；
6. 需要维护时生成 advisory manifest；
7. 用户接受后才 apply；
8. 结束时报告写入、审计和待处理项。

这样 Vault 才从“被动存档”变成“任务前召回、任务中约束、任务后复盘”的第二大脑。
