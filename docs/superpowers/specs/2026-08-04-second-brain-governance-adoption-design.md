# obsidian-suite：第二大脑治理与使用闭环设计

> 日期：2026-08-04
> 状态：设计已获用户确认，待自审后进入实施计划
> 范围：基于现有 obsidian-suite 治理内核，严格执行 Vault 的 `FILE-ROUTING-GUIDE.md` 与 `FILE-CONTENT-SPEC.md`，同时提升第二大脑的召回、维护和日常使用效果。
> 本文只定义目标、约束、流程、接口和验收标准，不授权直接实现或扩大 Vault 写入范围。

## 1. 决策摘要

采用“规则优先 + 不确定性人工确认 + 智能层受限增强”的组合方案：

1. 文件归属和内容规范是正式知识的准入条件。
2. 无法确定的归属、类型、冲突或替代关系进入待审核，不由系统猜测。
3. 召回、链接、MOC、过期检测和维护提案建立在已治理的知识之上。
4. 智能层可以推荐，但不能绕过规则直接改变 canonical 文件。
5. 维护写入采用提案 manifest、显式接受、capability、apply、verify、rollback 的事务闭环。

系统的目标不是让 Vault 看起来整齐，而是让用户能够放心地记录、快速地找回可信上下文，并理解每个结果为何可信、何时需要维护、如何安全修正。

## 2. 第一性原理

### 2.1 核心不变量

任何进入正式知识库的内容，都必须能回答：

- 它属于哪个唯一 owner 或知识域；
- 为什么放在这个路径；
- 遵循了哪一版内容规范；
- 当前是何种生命周期状态；
- 由什么证据、事件和用户确认记录支撑；
- 若被修改，如何验证和回滚。

如果这些问题无法回答，内容可以作为 Capture 或待审核材料保存，但不能伪装成 canonical 知识。

### 2.2 权威与智能必须分层

系统分为三层：

| 层 | 职责 | 允许的决策 |
|---|---|---|
| 权威层 | 读取并解释归属指引、内容规范、生命周期和 capability | 定义硬约束 |
| 执行层 | 路由、校验、审核、manifest、事务、验证和回滚 | 执行已授权动作 |
| 智能层 | 召回、排序、关联、MOC 候选、新鲜度和维护建议 | 只提供建议和证据 |

智能层不得覆盖权威层；规则不明确时，系统必须报告不确定性，而不是选择“看起来最合理”的答案。

### 2.3 严格性与可用性的平衡

严格治理只应阻断影响权威性的错误：错误归属、错误路径、格式缺失、策略冲突、越权写入和危险生命周期变更。

低风险增强应保持 advisory：补链、MOC 候选、索引更新、过期提醒和上下文补充不能阻塞日常捕获。

## 3. 归属指引与内容规范

### 3.1 职责边界

`FILE-ROUTING-GUIDE.md` 负责回答“去哪儿”：

- owner；
- 根目录与路径；
- 知识域；
- Inbox、审核区、归档区；
- 文件归属关系和例外路径。

`FILE-CONTENT-SPEC.md` 负责回答“以什么形态进去”：

- 文件类型；
- 命名和标题；
- 必填字段和章节；
- 标签、引用和链接；
- 生命周期字段；
- 内容类型与路径的兼容关系。

内容规范不得偷偷改变路径规则，路径规则也不得偷偷放宽内容要求。

### 3.2 Policy Bundle

两份人类可读文档可以物理分开，但插件必须把它们解析成一个统一、带版本和摘要的执行策略：

```yaml
policy_version: 1
policy_digest: "..."

routing:
  owners: "..."
  roots: "..."
  review_paths: "..."
  archive_paths: "..."
  exceptions: "..."

content:
  note_types: "..."
  naming_rules: "..."
  required_fields: "..."
  required_sections: "..."
  lifecycle_rules: "..."

resolution:
  precedence:
    - explicit-rule
    - area-rule
    - note-type-rule
    - global-default
  ambiguity: pending-review
  conflict: hard-block
```

现有 `docs/vault-policy.yaml` 作为机器可读执行投影。人类文档仍是规范来源；策略投影必须能反查来源文档、版本和摘要。投影失效、过期或无法解析时，正式维护写入必须 fail-closed；只有 Inbox 捕获可以进入明确标记为 degraded 的降级路径。

### 3.3 规则解析

解析顺序为：

```text
明确例外规则
    >
具体知识域规则
    >
文件类型规则
    >
全局默认规则
```

同一层的多个匹配不得使用隐式的“第一条优先”：

- 唯一匹配：继续执行；
- 无匹配：使用显式默认，或进入待归属；
- 多匹配：冲突阻断；
- 规则过期：阻断正式写入。

### 3.4 违规分类

硬阻断包括：无 owner、路径无法映射、多规则冲突、目录不允许该类型、必填字段缺失、类型无法识别、策略失效和 capability 缺失。

待审核包括：多个可能知识域、内容类型不明确、疑似重复、可能 supersede 旧文件、归档原因不明确。

建议提醒包括：缺少相关链接、MOC 候选、可能过期、标签不完整和来源证据不足。

每次验证都返回统一的可读结果：

```text
decision: accept | repair | review | block
owner: ...
target_path: ...
content_type: ...
matched_routing_rule: ...
matched_content_rule: ...
violations: ...
warnings: ...
policy_version: ...
policy_digest: ...
```

## 4. 文件生命周期

### 4.1 状态机

```text
Capture
  -> Pending-Ownership
  -> Pending-Validation
       -> Needs-Repair
       -> Pending-Review
       -> Canonical
  -> Indexed / Recallable
       -> Fresh
       -> Stale
       -> Conflicted
       -> Superseded
       -> Archived
```

状态转换必须由策略和 manifest 解释，不能通过手工移动文件绕过验证。到期不会自动续期；必须选择刷新、替代或归档。

### 4.2 文件状态与操作事件分离

文件状态描述“现在是什么”，例如 `canonical`、`stale`、`conflicted` 和 `archived`。

操作事件描述“发生了什么”，例如 `create`、`route`、`validate`、`link`、`refresh`、`supersede`、`archive` 和 `restore`。

状态可以重新计算，事件必须保留审计痕迹。事件和 manifest 中记录：策略版本、策略摘要、四象限、来源、置信度、目标路径、前后 SHA-256、用户接受和 verify 结果。

## 5. 三个问题的控制面

### 5.1 新文件：归属与内容准入

用户先表达内容和意图，系统生成候选 owner、路径、类型和规范结果。

高置信度且合规的内容才进入 canonical；低置信度或不合规内容进入 Capture、Needs-Repair 或 Pending-Review。

建议提案至少包含：

```yaml
operation: create
source: user-input
proposed_owner: "..."
proposed_path: "..."
content_spec: "..."
confidence: 0.0
quadrant: shared-known
policy_version: 1
policy_digest: "..."
```

### 5.2 已有知识：召回与复用

召回不是相似文件列表，而是有界的证据包：

```text
canonical
related
freshness
conflicts
gaps
```

排序优先级为：canonical、同一主题相关内容、待审核内容、过期或已替代内容。每一项必须说明命中的 owner、路径、MOC、链接、类型、新鲜度和来源层。

读预算和链接建议数量必须有界。现有 recall 设计中的 INDEX/MOC 起始、canonical 优先、有限读取和最多 5 条链接建议继续作为默认约束。

### 5.3 已有知识：维护提案

过期、冲突、孤儿、重复和 supersedes 关系先生成维护提案，不直接重写 Vault：

```yaml
operation: maintenance
target: "..."
reason: stale | conflict | orphan | duplicate | supersede
evidence: "..."
recommended_action: "..."
risk: "..."
requires_confirmation: true
```

正式维护沿用现有事务序列：`build_manifest -> accept -> drop capability -> apply -> verify -> rollback when authorized`。删除、隐式归档、隐式合并、隐式重排和无审核移动均不支持。

## 6. 四象限交互协议

四象限描述当前任务的认知状态，是事件和 manifest 元数据，不是普通笔记的 frontmatter、文件类型或 PARA 目录。

| 象限 | 判断 | Agent 行为 | Vault 行为 |
|---|---|---|---|
| 共同已知 | 目标、背景和交付标准明确 | 直接执行，不重复提问 | 复用已治理知识 |
| 我的未知 | 用户知道但 Agent 不知道 | 只问会改变结果的问题 | owner 或边界不明时留在待处理区 |
| 你的未知 | Agent 知道但用户未必知道 | 展示风险、替代方案和缺口 | 先说明，用户确认后再沉淀 |
| 共同未知 | 现有证据无法确定 | 形成假设和最小实验 | 记录为实验或待验证材料 |

“未知”不等于“禁止记录”：未知材料可以保存，但不能伪装成正式知识。

提问也必须有边界：每个问题都应说明“不回答会影响什么”，并尽量一次只询问一个能改变路由或结论的问题。

## 7. 日常使用闭环

```text
记录
  -> 系统归属与校验
  -> 形成可召回知识
  -> 实际使用与引用
  -> 发现过期、冲突和缺口
  -> 用户确认维护提案
  -> 知识重新变得可靠
```

日常入口分为：

1. Capture：快速记录，不用表单阻塞思考；
2. Recall：返回结论候选、依据、相关内容、新鲜度、冲突和下一步；
3. Maintain：只展示有限、排序后的可行动维护项。

系统只在以下情况打断用户：无法确定归属、规则冲突、内容规范会影响正式入库、潜在覆盖或 supersede、召回存在高风险新旧冲突。

系统不应为低风险补链、索引更新、MOC 候选和新鲜度计算打断用户。

## 8. 可观测指标

### 8.1 合规硬指标

- 正式写入通过归属校验：100%；
- 正式写入通过内容规范校验：100%；
- 无 capability 的正式写入、移动、归档和删除：0；
- 规则冲突被静默解决：0；
- 每个 canonical 文件都有 owner、类型、生命周期、策略版本和可追溯事件。

### 8.2 第二大脑效果指标

- Top-3 canonical 命中率；
- 链接建议 precision；
- 新鲜度判断准确率；
- 冲突、孤儿、重复和 supersedes 发现率；
- 证据包完整率；
- 维护提案接受率。

### 8.3 使用成本指标

- 普通捕获是否能一次完成；
- 不确定场景平均澄清问题数；
- 低价值提醒数量；
- 待审核队列是否持续增长；
- 用户完成一次维护提案所需步骤。

准确率不能脱离误报、打断次数和队列增长率单独衡量。过度严格导致用户绕开系统，同样属于治理失败。

## 9. 测试矩阵与上线门槛

### 9.1 必测场景

- 明确 owner、路径、类型：自动通过；
- 缺 owner：进入待归属；
- owner 与路径不一致：硬阻断；
- 必填章节缺失：进入修复；
- 多路由规则同时匹配：冲突阻断；
- 疑似重复：生成维护提案；
- canonical 过期：标记 stale，不自动改写；
- supersede 关系：请求确认；
- 召回命中新旧版本：canonical 优先并展示冲突；
- 策略版本失效：禁止正式写入；
- 重放同一事件：得到一致决策；
- 四象限各状态：验证提问、建议、实验和写入边界。

### 9.2 上线顺序

```text
规范文档检查
  -> Policy Bundle 一致性检查
  -> 路由与内容单元测试
  -> 生命周期集成测试
  -> 召回与维护基准测试
  -> 真实 Vault 只读审计
  -> 用户确认少量提案
  -> 开放正式写入能力
```

真实 Vault 的首次运行必须只读，重点确认 canonical 识别、冲突、过期、孤儿、重复和召回排序的误报情况，并证明没有未授权写入。

### 9.3 发布阻断项

以下任意情况都不能进入正式运行：

- schema 硬错误；
- Markdown 与 policy 投影漂移；
- 未接受的正式目录写入；
- 缺失索引证据或 manifest；
- verify 后 SHA-256 不一致；
- 跨 Vault 读写；
- 未记录的 bypass；
- 规则冲突未进入待审核。

## 10. 分阶段边界

### Phase 0：契约固化

确认人类规范、Policy Bundle、策略版本和 golden cases，优先做只读审计与一致性测试。

### Phase 1：治理内核

强化 policy loader、validator、router、manifest、capability、apply、verify 和 rollback 的边界。

### Phase 2：第二大脑闭环

完善 recall、link、MOC、freshness、supersedes、冲突和缺口报告，并保持 advisory 默认。

### Phase 3：有限自动化

只有 Phase 1 和 Phase 2 连续达到指标后，才评估低风险的自动刷新、自动归档或批量维护；默认仍关闭，所有动作继续保留事务与回滚。

## 11. 最终成功定义

这套设计完成后，系统必须满足：

1. 写入不污染；
2. 召回不误导；
3. 维护不失控；
4. 所有决策可解释、可验证、可回滚。

第二大脑不是一个文件堆或相似度搜索器，而是“被治理的记忆系统”：它以规范保证可信，以召回降低重新理解成本，以维护闭环保持知识的新鲜度，并在不确定时明确承认不确定。
