# obsidian-suite 治理内核 v0.3 优化设计

## 1. 目标

将现有的 Hook、策略、能力、Recall 和维护模块收敛为一个可证明的治理控制面，解决四类问题：

1. 授权对象与实际写入对象不完全一致。
2. Write、Edit、MultiEdit 的事后审计覆盖不完整。
3. 策略同步只验证版本标记，不能证明语义一致。
4. Recall 和维护在大 Vault 中重复扫描，现有 read budget 不是实际 I/O 预算。

本设计的终态不是“自动修复 Vault”，而是：在全新安装、配置缺失、策略漂移、扫描不完整或外部写入结果未知时，都能安全降级、明确解释并保留审计证据。

## 2. 非目标

- 不自动创建、覆盖或同步用户 Vault 中的治理文档。
- 不自动移动、归档、删除、合并或重排用户笔记。
- 不把启发式关键词识别作为写入授权依据。
- 不把普通 Claude Write/Edit/MultiEdit 宣称为完全原子事务。
- 不通过放宽正式目录门禁来让真实 Vault 审计结果变绿。

## 3. 设计不变量

### 3.1 范围确定性

每个受治理目标必须绑定到唯一的 vault_id。路径大小写、realpath、符号链接、junction/reparse point 和多个 Vault 不能导致不同模块得出不同结论。无法唯一确定 Vault 时必须拒绝，而不是猜测。

### 3.2 授权与效果一致

授权必须绑定具体的 batch、目标、操作和策略摘要。一个工具调用包含多个受治理目标时，必须整体评估；任一目标失败，整个 batch 拒绝。

### 3.3 单一策略权威

Policy Contract 是唯一语义源。机器策略和人类文档之间使用可验证的 policy_digest 投影关系，不再只依赖 policy_version。

### 3.4 安全优先于可用性

策略缺失、策略损坏、范围歧义、审计无法写入或能力状态不可信时，受治理写入拒绝。维护建议可以降级，但授权结论不能因建议失败而放宽。

### 3.5 成本有边界

文件扫描、读取字节数、耗时和结果数量都必须有独立预算。部分结果必须携带 partial 或 stale 状态，不能伪装成完整结果。

## 4. 总体架构

~~~mermaid
flowchart LR
    A["Claude Hook 输入"] --> B["EventAdapter"]
    B --> C["VaultContext"]
    C --> D["PolicyContract"]
    D --> E["AuthorizationEngine"]
    E --> F["Capability State"]
    F --> G["实际 Write/Edit/MultiEdit"]
    G --> H["PostObserver"]
    H --> I["SnapshotService"]
    I --> J["审计、Recall、维护报告"]
    C --> K["Doctor / Onboarding"]
    D --> K
~~~

模块职责：

| 模块 | 职责 | 不负责 |
| --- | --- | --- |
| EventAdapter | 将 Hook 输入标准化为批量变更事件 | 不做策略判断 |
| VaultContext | 解析 Vault、目标范围和唯一身份 | 不加载治理规则 |
| PolicyContract | 加载策略、验证 digest、报告源文档状态 | 不改写源文档 |
| AuthorizationEngine | 评估目标、能力和策略 | 不执行文件写入 |
| PostObserver | 核验实际结果并生成观察事件 | 不重新发放能力 |
| SnapshotService | 生成可缓存、带预算的 Vault 快照 | 不改变 Vault |
| Doctor | 汇总配置、策略、状态和运行时诊断 | 不自动修复 |

建议新增边界模块：

- hooks/lib/event_adapter.py
- hooks/lib/vault_context.py
- hooks/lib/authorization.py
- hooks/lib/snapshot_service.py

现有 config.py、policy.py、state.py、recall.py、maintenance.py 保留，但通过上述边界对象协作，避免各自重复解析 Vault 和事件。

## 5. 统一事件模型

### 5.1 MutationEnvelope

~~~text
MutationEnvelope
- event_id
- batch_id
- tool_name
- received_at
- vault_id
- mutations[]

Mutation
- target_abs
- target_rel
- operation: create | edit | move | restore
- scope: governed | external
- capability
- pre_sha256
- proposed_sha256
- target_binding
~~~

Write、Edit 和 MultiEdit 都必须转换为同一结构。MultiEdit 的多个编辑可以合并为同一目标的一个 proposed image，但事件中仍保留每个原始编辑的摘要和顺序。

### 5.2 范围规则

- 所有 Vault 内目标必须属于同一个 vault_id。
- 同一工具调用混合 Vault 内和 Vault 外目标时拒绝，并要求调用方拆分。
- 同一目标的多次编辑必须在前置阶段重建最终 proposed image。
- 前置阶段只有在所有 mutation 通过后才返回 allow。
- PostToolUse 按 batch 和 mutation 逐个记录实际结果。

### 5.3 审计事件

至少包含以下事件类型：

~~~text
governance_preflight_allowed
governance_preflight_blocked
governance_post_observed
governance_effect_unknown
governance_bypass
~~~

事件必须包含 event_id、batch_id、vault_id、目标相对路径、操作、决策、原因码、策略摘要和结果 hash。不得写入笔记正文、凭据或完整用户对话。

## 6. VaultContext

### 6.1 解析优先级

1. 显式 OBSIDIAN_VAULT_PATH。
2. 从当前工作目录向上查找 .obsidian/。
3. 无结果则返回 needs_setup。

所有来源都通过同一规范化流程：

~~~text
expanduser
abspath
realpath
normcase
slash normalization
reparse/junction validation
~~~

### 6.2 唯一身份

~~~text
VaultContext
- vault_id
- root_abs
- root_canonical
- configuration_source
- configured
- exists
- is_reparse_free
- ambiguity
~~~

config.py 和 state.py 不再维护两套 Vault 解析逻辑。状态、能力和快照缓存都使用同一个 vault_id。

## 7. PolicyContract

### 7.1 权威关系

Vault 内的结构化 Policy Contract 是唯一语义源。插件内置策略是安装时可读取的默认投影，不能替代用户明确配置的 Vault 策略。

人类文档作为可审阅投影，必须声明：

~~~text
contract_id
policy_version
policy_digest
source_role
~~~

### 7.2 状态

~~~text
needs_setup
policy_missing
policy_invalid
projection_drift
capture_only
ready
~~~

规则：

- needs_setup：无可识别 Vault，外部路径保持不受插件影响。
- policy_missing / policy_invalid：所有受治理写入拒绝。
- projection_drift：正式目录写入拒绝，Inbox 允许降级捕获。
- capture_only：允许捕获，但不能声明 canonical。
- ready：允许经过能力授权的正式操作。

### 7.3 同步验证

policy_digest 对规范化 Policy Contract 计算 SHA-256。源文档不再只携带版本号；它必须声明对应的 contract digest。digest 不匹配时只报告 drift，不自动改写文档。

## 8. 能力状态机

能力记录绑定：

~~~text
capability_id
vault_id
batch_id
target
operation
policy_digest
issued_at
remaining_uses
hmac_sha256
~~~

状态：

~~~text
issued → consumed → effect_observed
                         ↘ effect_unknown
~~~

设计规则：

- 能力在实际工具写入前消费，防止重放。
- 目标和操作必须精确匹配。
- post hook 不重新发放能力。
- 工具失败或 post hook 缺失时保留 effect_unknown，由 Doctor 报告。
- bypass 仍必须记录 actor、reason、batch 和目标。

## 9. SnapshotService

### 9.1 快照内容

快照只包含元数据和摘要：

~~~text
relative_path
file_size
mtime
content_sha256
frontmatter_summary
link_summary
validation_status
route_status
freshness_status
authority_status
~~~

不保存正文，不向 Vault 写入索引文件。

### 9.2 缓存键和预算

缓存按以下身份隔离：

~~~text
vault_id + policy_digest + filesystem_revision
~~~

预算包括：

~~~text
max_files_scanned
max_bytes_read
max_wall_time
max_result_items
~~~

快照返回 complete、partial、stale 或 failed。PreToolUse 不依赖全 Vault 扫描；PostToolUse 只做增量观察；完整审计由 Stop 或 Doctor 执行。

## 10. Doctor

新增只读 Skill(obsidian-suite:doctor)，检查：

- Python 3 可执行性；
- manifest 和 hooks；
- CLAUDE_PLUGIN_ROOT 路径；
- Vault 存在性和唯一性；
- Policy Contract 完整性和 digest；
- 投影文档缺失或漂移；
- 状态目录权限；
- 未完成事务；
- effect_unknown 事件；
- 当前 onboarding 状态和精确修复建议。

Doctor 不输出正文、凭据或完整请求内容，也不执行写入。

## 11. 分阶段实施

### 阶段一：Mutation Control Plane

- 实现事件标准化和 batch_id。
- 让 PostToolUse 覆盖三类工具。
- 实现全批次授权和混合范围拒绝。
- 逐目标记录 pre/post hash。
- 将能力绑定到目标和操作。

### 阶段二：VaultContext 与 PolicyContract

- 合并 Vault 解析逻辑。
- 增加 canonical path 和 vault_id。
- 引入 policy digest 和 projection drift。
- 将正式写入状态切换到 ready 门禁。

### 阶段三：SnapshotService

- 统一快照入口。
- 增加增量缓存。
- 引入真实扫描预算和完整性标记。
- 让 Recall、Freshness、Link、MOC、Maintenance 共享快照。

### 阶段四：Doctor 与发布门禁

- 新增 Doctor skill。
- 增加干净安装、无配置、多 Vault、含空格路径和大 Vault 测试。
- 发布包仅包含运行时目录。
- 保留真实 Vault 只读审计，禁止自动修复。

## 12. 测试与验收

### 单元测试

- 路径大小写、realpath、junction、reparse point。
- 多 Vault 歧义。
- Policy digest 和同版本语义变化。
- MutationEnvelope 的三类工具转换。
- MultiEdit proposed image 和全批次拒绝。
- 能力重放、目标错配、状态损坏和并发。
- 快照预算耗尽和 partial/stale 标记。

### Hook 集成测试

- Write/Edit/MultiEdit 均有 pre/post 对应事件。
- 混合 Vault 内外目标被拒绝。
- 实际 post hash 与 proposed hash 不一致时产生 drift。
- 外部写入失败或 post 缺失时产生 effect_unknown。
- 审计不可写时 fail-closed。

### 发布测试

- 清洁插件目录可通过 manifest 校验。
- 无第三方 Python 包依赖时可启动。
- 插件路径含空格时 Hook 可启动。
- 无 Vault 时为 needs_setup，不影响外部路径。
- 缺策略时正式写入拒绝。
- 策略和投影一致时为 ready。
- 大 Vault 达到预算时不改变授权结果。

### 验收条件

1. 未授权目标不能写入。
2. 每个实际 Vault 变更都有 batch 和 mutation 审计证据。
3. 部分扫描不能伪装成完整结果。
4. 正式治理不依赖 cwd 猜测或版本号猜测。
5. 插件不自动改写用户治理文档。
6. 全新安装可以安全启动并给出下一步。
7. 现有测试基线 247 tests passed, 1 skipped 不回归。
8. 发布包不携带测试、计划、设计文档和 CodeGraph 索引。

## 13. 当前基线与风险

当前工作树已经具备 manifest 校验、Python 标准库运行、onboarding 状态和只读审计能力。全新安装可以加载并安全降级，但在没有 Vault 配置、策略源或同步投影时不属于完整 ready 状态。

现有真实 Vault 的治理问题属于用户数据的 onboarding 结果，不应在本设计中通过自动重写解决。实施时必须保持现有用户改动，不覆盖无关工作树变化，也不执行未经授权的 Git commit 或 push。
