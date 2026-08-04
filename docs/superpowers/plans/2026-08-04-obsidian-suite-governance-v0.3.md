# obsidian-suite 治理内核 v0.3 Implementation Plan

> For agentic workers: REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** 将 obsidian-suite 从分散的 Hook 门禁升级为统一的、可审计、可预算、可安全降级的治理控制面。

**Architecture:** 先引入统一的 VaultContext、MutationEnvelope、PolicyContract 和 SnapshotService，再逐步让现有 Hook、状态、Recall 和维护模块依赖这些边界对象。普通 Write/Edit/MultiEdit 继续由 Claude 执行，插件负责前置授权和后置效果观测；需要备份和回滚的维护操作继续走 Manifest 事务执行器。

**Tech Stack:** Python 3 标准库、Claude Code plugin manifest/hooks、现有 unittest 测试体系、Windows PowerShell 验证命令。

## Global Constraints

- Python 3 标准库依赖保持不变。
- 诊断、Recall、维护和发布测试不得写入真实 Vault；真实 Vault 只允许显式 opt-in 的只读审计。
- 正式 Vault 写入必须 fail-closed；建议扫描失败不得放宽写入授权。
- Write、Edit、MultiEdit 必须使用同一 MutationEnvelope，并以 batch 为授权边界。
- 混合 Vault 内外目标的单次工具调用拒绝，不进行局部放行。
- Policy Contract 是唯一语义源；插件不得自动创建或覆盖用户治理文档。
- 保留工作树已有变更，不清理、不回退、不覆盖无关文件。
- 每个行为变更必须先写失败测试并确认失败，再实现最小通过版本。
- 当前会话不执行 git commit 或 git push；用 diff、测试和审计报告作为检查点。
- 完成声明必须有新鲜验证证据。

---

## Task 1: MutationEnvelope 和事件适配器

**目标：** 让 Write、Edit、MultiEdit 进入同一个批量事件模型；本任务不改变最终写入行为。

**Files:**
- Create: hooks/lib/event_adapter.py
- Create: tests/unit/test_event_adapter.py
- Create: tests/hook/test_mutation_envelope.py
- Modify: tests/helpers.py only when the hook runner needs a reusable batch fixture

**Interfaces:**

    @dataclass(frozen=True)
    class Mutation:
        target_abs: str
        target_rel: str
        operation: str
        scope: str
        capability: str
        pre_sha256: Optional[str]
        proposed_sha256: Optional[str]
        source_index: int

    @dataclass(frozen=True)
    class MutationEnvelope:
        event_id: str
        batch_id: str
        tool_name: str
        vault_id: Optional[str]
        mutations: tuple[Mutation, ...]
        mixed_scope: bool

    def normalize_tool_event(data: dict, *, vault_context) -> MutationEnvelope:
        ...

**TDD steps:**

- [ ] 写失败测试：Write create/edit、Edit proposed image、MultiEdit 同目标合并、混合 scope、非法 preimage。
- [ ] 运行：

      python -m unittest discover -s tests/unit -p test_event_adapter.py -v
      python -m unittest discover -s tests/hook -p test_mutation_envelope.py -v

  Expected: FAIL，因为 event_adapter.py 和新接口不存在。
- [ ] 实现最小适配器：
  1. 规范化 tool_name。
  2. 重建 Edit 和 MultiEdit 的最终 proposed image。
  3. 计算 pre/proposed SHA-256。
  4. 通过 VaultContext 标记 governed/external。
  5. 对缺失路径、非法编辑和不确定 preimage 返回稳定 ValueError 原因码。
- [ ] 重新运行两个 targeted unittest，Expected: PASS。
- [ ] 增加对抗性输入：重复目标、replace_all、空内容、Unicode、路径大小写变化、..、外部路径、一个合法目标加一个不存在目标。
- [ ] 运行 git diff --check -- hooks/lib/event_adapter.py tests/unit/test_event_adapter.py tests/hook/test_mutation_envelope.py。

**交付标准：** 三类工具得到同一事件结构；任何无法确定 proposed image 的输入都不能变成空内容并继续授权。

---

## Task 2: VaultContext 和 PolicyContract

**目标：** 统一 config、state、policy、onboarding 的 Vault 身份，并把策略同步从版本标记升级为 digest 契约。

**Files:**
- Create: hooks/lib/vault_context.py
- Create: tests/unit/test_vault_context.py
- Modify: hooks/lib/config.py
- Modify: hooks/lib/state.py
- Modify: hooks/lib/policy.py
- Modify: hooks/lib/onboarding.py
- Modify: tests/unit/test_config.py
- Modify: tests/unit/test_state.py
- Modify: tests/unit/test_policy.py
- Modify: tests/unit/test_onboarding.py

**Interfaces:**

    @dataclass(frozen=True)
    class VaultContext:
        vault_id: Optional[str]
        root_abs: Optional[str]
        root_canonical: Optional[str]
        configuration_source: str
        configured: bool
        exists: bool
        is_reparse_free: bool
        ambiguity: tuple[str, ...]

    def resolve_vault_context(
        targets: Optional[list[str]] = None,
        *,
        cwd: Optional[str] = None,
    ) -> VaultContext:
        ...

    @dataclass(frozen=True)
    class PolicyContract:
        policy: Optional[dict]
        source_path: Optional[str]
        policy_version: Optional[int]
        policy_digest: Optional[str]
        status: str
        errors: tuple[str, ...]
        warnings: tuple[str, ...]

    def load_policy_contract(context: VaultContext) -> PolicyContract:
        ...

**TDD steps:**

- [ ] 写失败测试：显式环境变量优先、cwd discovery、Windows 大小写统一、多 Vault 歧义、reparse root、同版本不同 digest。
- [ ] 运行：

      python -m unittest discover -s tests/unit -p test_vault_context.py -v
      python -m unittest discover -s tests/unit -p test_policy.py -v
      python -m unittest discover -s tests/unit -p test_onboarding.py -v

  Expected: FAIL，因为新 context 和 policy contract 不存在。
- [ ] 实现统一路径规范化：expanduser、abspath、realpath、normcase、slash normalization 和 reparse 检查。
- [ ] 让 config.py 的 resolve_vaults、is_vault_path、vault_root_of 委托 VaultContext；让 state.py 的 _configured_vaults 使用同一实现。
- [ ] 实现策略路径优先级：显式 OBSIDIAN_POLICY_PATH；Vault 内 docs/vault-policy.yaml；插件内置策略只作为诊断/Inbox 降级 fallback，不能产生 ready。
- [ ] 对规范化 Policy Contract 计算 policy_digest；源文档必须声明 contract_id、policy_version、policy_digest、source_role。
- [ ] 将 onboarding 映射为 needs_setup、policy_missing、policy_invalid、projection_drift、capture_only、ready；正式写入不能只检查 policy_version。
- [ ] 运行本任务 targeted unittest，Expected: PASS。
- [ ] 对抗性验证：不存在 Vault 不创建目录；伪造 version marker 不进入 ready；cwd 改变不污染缓存；config/state 返回相同 vault_id；越界 source document 被拒绝。
- [ ] 运行：

      python -m unittest discover -s tests/unit -t . -v
      git diff --check

**交付标准：** 所有模块对同一目标返回相同 Vault 身份；同一版本但 digest 不同会阻止正式写入。

---

## Task 3: 批量授权、PostToolUse 观测和目标级能力

**目标：** 让前置授权覆盖整个 MutationEnvelope，让 PostToolUse 覆盖三类工具，并将能力绑定到目标、操作和策略摘要。

**Files:**
- Modify: hooks/hooks.json
- Modify: hooks/pre-write-guard.py
- Modify: hooks/post-write-processor.py
- Modify: hooks/pre-skill-marker.py
- Modify: hooks/lib/mark.py
- Modify: hooks/lib/state.py
- Modify: skills/writing/SKILL.md
- Create: tests/hook/test_batch_authorization.py
- Modify: tests/hook/test_governance_flow.py
- Modify: tests/hook/test_capability_scope.py
- Modify: tests/hook/test_post_stop.py
- Modify: tests/unit/test_state.py

**Interfaces:**

    def evaluate_envelope(envelope, contract, state) -> dict:
        # decision plus one result per mutation
        ...

    def observe_envelope(envelope, raw_post_tool_data, state) -> dict:
        # observed, failed or unknown per mutation
        ...

    def mark_effect_unknown(batch_id: str, reason: str) -> bool:
        ...

**TDD steps:**

- [ ] 写失败测试：Edit post 观测、MultiEdit 每目标观测、混合 scope 整体拒绝、一个 mutation 失败则全 batch 拒绝、重复 batch 拒绝。
- [ ] 运行：

      python -m unittest discover -s tests/hook -p test_batch_authorization.py -v
      python -m unittest discover -s tests/hook -p test_governance_flow.py -v

  Expected: FAIL，因为 PostToolUse 目前只匹配 Write，pre hook 只返回首目标结果。
- [ ] 将 hooks.json 的 PostToolUse matcher 改为 Write|Edit|MultiEdit。
- [ ] 改造 pre-write-guard.py：
  1. 使用 EventAdapter。
  2. 混合 scope 直接 deny。
  3. 先评估全部 mutations。
  4. 任一失败则不消费后续能力。
  5. allow 时记录 batch 和每目标 decision detail。
  6. 不在 pre hook 运行全 Vault snapshot。
- [ ] 改造能力流程：
  1. writing skill 在目标确定后使用 mark.py drop --capability writing --target <absolute-target>。
  2. pre-skill-marker.py 不再发放无目标 writing 能力；旧 marker 只能标记 legacy。
  3. state.has_capability 校验 vault_id、target、operation、policy_digest、remaining target。
  4. 维护能力继续要求 accepted manifest。
  5. 重放、目标错配和 HMAC 失败全部 deny。
- [ ] 改造 post-write-processor.py：
  1. 用同一 EventAdapter 重建 envelope。
  2. 读取 Write、Edit、MultiEdit 的实际 post image。
  3. 每个 mutation 生成 observed event。
  4. hash 不一致生成 drift；工具错误或无法确认生成 effect_unknown。
  5. 将维护入口保留为单次 snapshot 接口，避免重复读取同一目标正文。
- [ ] 运行：

      python -m unittest discover -s tests/hook -p test_batch_authorization.py -v
      python -m unittest discover -s tests/hook -p test_governance_flow.py -v
      python -m unittest discover -s tests/hook -p test_capability_scope.py -v
      python -m unittest discover -s tests/hook -p test_post_stop.py -v
      python -m unittest discover -s tests/unit -p test_state.py -v

  Expected: PASS。
- [ ] 对抗性审查：合法+越界混合 batch、batch 重放、工具失败、PostToolUse 缺失/重复/乱序、文件在 post 前被外部修改、两个进程并发消费。
- [ ] 运行：

      claude plugin validate --strict .claude-plugin/plugin.json
      claude plugin validate --strict .claude-plugin/marketplace.json
      python -m compileall -q hooks tests
      git diff --check

**交付标准：** 未授权目标不能写入；每个实际 Vault 目标有对应 batch 和 mutation 证据；PostToolUse 不再遗漏 Edit/MultiEdit。

---

## Task 4: SnapshotService、Doctor 和发布门禁

**目标：** 让 read budget 成为真实文件、字节、耗时和结果预算，并提供只读 Doctor 和清洁安装验证。

**Files:**
- Create: hooks/lib/snapshot_service.py
- Create: skills/doctor/SKILL.md
- Create: tests/unit/test_snapshot_service.py
- Create: tests/hook/test_doctor_hook.py
- Modify: hooks/lib/recall.py
- Modify: hooks/lib/maintenance.py
- Modify: hooks/post-write-processor.py
- Modify: hooks/stop-report.py
- Modify: hooks/prompt-intent.py
- Modify: README.md
- Modify: tests/unit/test_recall.py
- Modify: tests/unit/test_maintenance.py
- Modify: tests/integration/test_release_gates.py

**Interfaces:**

    @dataclass(frozen=True)
    class SnapshotBudget:
        max_files_scanned: int
        max_bytes_read: int
        max_wall_time_ms: int
        max_result_items: int

    @dataclass(frozen=True)
    class SnapshotResult:
        status: str
        vault_id: str
        policy_digest: Optional[str]
        notes: dict
        indexes: tuple[str, ...]
        mocs: tuple[str, ...]
        files_scanned: int
        bytes_read: int
        elapsed_ms: int
        snapshot_digest: str

    def get_snapshot(context, contract, budget: SnapshotBudget) -> SnapshotResult:
        ...

**TDD steps:**

- [ ] 写失败测试：文件预算、字节预算、未变化文件缓存、PreToolUse 不触发全 Vault 扫描。
- [ ] 运行：

      python -m unittest discover -s tests/unit -p test_snapshot_service.py -v

  Expected: FAIL，因为 SnapshotService 不存在。
- [ ] 实现按 vault_id、policy_digest、filesystem_revision 隔离的增量快照；未变化文件复用摘要，超过预算返回 partial，权限/编码/竞争错误返回稳定失败状态。
- [ ] 让 Recall、Maintenance、Link、Freshness、MOC 和 conflict 分析共享同一 SnapshotResult；结果暴露 complete/partial/stale/failed 以及实际计数。
- [ ] 新增只读 Skill(obsidian-suite:doctor)，检查 Python、manifest/hooks、VaultContext、PolicyContract、状态目录、未完成事务、effect_unknown 和下一步建议。
- [ ] 更新 prompt intent 和 Stop report：Doctor 只诊断；Stop report 输出扫描预算和完整性状态；不把 partial 结果当 canonical。
- [ ] 运行：

      python -m unittest discover -s tests/unit -p test_snapshot_service.py -v
      python -m unittest discover -s tests/unit -p test_recall.py -v
      python -m unittest discover -s tests/unit -p test_maintenance.py -v
      python -m unittest discover -s tests/hook -p test_doctor_hook.py -v
      python -m unittest discover -s tests/integration -p test_release_gates.py -v

  Expected: PASS。
- [ ] 进行单变量性能实验：临时 Vault 分别改变文件数量、平均文件大小、修改文件比例、错误文件比例；记录 files_scanned、bytes_read、elapsed_ms、status、snapshot_digest。
- [ ] 验收信号：预算上限生效；只改一个文件时不重读未变化文件；PreToolUse 不依赖完整 snapshot。
- [ ] 验证清洁安装：manifest strict validate、compileall、路径含空格、无 Vault、缺策略和 ready 状态。
- [ ] 发布包只包含 .claude-plugin、hooks、skills、docs、README.md，不包含 tests、plans、specs、.codegraph。

**交付标准：** 维护建议可以降级但不改变授权；Doctor 能解释 fresh install 的每个阻断原因；发布包在干净目录中可启动。

---

## Task 5: 独立对抗性审查和最终验证

**目标：** 在完成声明前，用独立视角攻击不变量、状态机和发布边界。

**Files:**
- Modify: tests/hook/test_batch_authorization.py
- Modify: tests/unit/test_vault_context.py
- Modify: tests/unit/test_policy.py
- Modify: tests/unit/test_snapshot_service.py
- Modify: tests/integration/test_release_gates.py
- Review only: all changed runtime files

**Review steps:**

- [ ] 运行全量测试：

      python -m unittest discover -s tests -t .

  Expected: all tests pass；既有 skipped 测试必须有明确原因。
- [ ] 运行：

      claude plugin validate --strict .
      claude plugin validate --strict .claude-plugin/plugin.json
      claude plugin validate --strict .claude-plugin/marketplace.json
      python -m compileall -q hooks skills tests
      git diff --check
- [ ] 在 OBSIDIAN_VAULT_PATH 显式配置时运行真实 Vault 只读审计，确认写入计数为 0、移动列表为空、日志没有正文和凭据。
- [ ] 对每个不变量执行四象限审查：
  1. 共同已知：逐项对照 v0.3 规格、验收标准和不变量。
  2. 我的已知、你的未知：检查 Python、Windows 文件语义、Hook 超时、状态目录和真实 Vault 规模；显著缺口用最小实验验证。
  3. 我的未知、你的已知：主动攻击重放、混合范围、部分 batch、策略伪造、post 缺失、缓存污染和发布泄漏。
  4. 共同未知：把不确定点写成单变量实验，记录成功/失败信号；失败时回到对应不变量并调整设计或实现。
- [ ] 输出对抗性审查记录，字段必须为：

      invariant
      attack
      observed_result
      evidence
      severity
      fix_or_accepted_risk
      regression_test

- [ ] 未通过的高风险不变量不得进入完成声明。
- [ ] 最终 diff 自审：无无关文件覆盖、无真实 Vault 写入、无敏感日志、无未验证完成声明、无 commit/push。

## Implementation Handoff

本计划按四个可独立验收的子项目执行：先完成 Task 1，再完成 Task 2，之后完成 Task 3，最后完成 Task 4 和 Task 5。Task 3 之前不得宣称批量授权已经完成；Task 4 之前不得宣称真实 I/O budget 已完成；Task 5 未通过不得宣称整个 v0.3 完成。
