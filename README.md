# obsidian-suite

面向 Codex 的受治理 Obsidian 知识库插件。它把写作、生命周期、链接、召回和 Kepano 工具路由放进同一个可审计工作流，并保留 Claude Code 兼容入口。

## 核心保证

- **写入不污染**：先路由、校验和一次性能力授权，再允许写入；未经审查的内容不会直接进入正式目录。
- **召回不误导**：区分 canonical、related、freshness、conflicts 和 gaps，并暴露证据来源与排序理由。
- **维护不失控**：生命周期、链接和回滚先生成可审查 manifest，用户接受后才执行。
- **可解释、可验证、可回滚**：记录策略、能力、目标、前后 SHA-256 和结果状态。

插件不自动删除、合并、归档、重排或覆盖用户的治理文档和正式笔记。

## Codex 安装

```powershell
codex plugin marketplace add cxin21/obsidian-suite --ref main
codex plugin marketplace list
codex plugin list --marketplace obsidian-suite-marketplace --available --json
codex plugin add obsidian-suite@obsidian-suite-marketplace
```

如果 CLI 返回的 `marketplaceName` 不是 `obsidian-suite-marketplace`，使用实际名称：

```powershell
codex plugin add obsidian-suite@<marketplaceName>
codex plugin list --json
```

Codex 安装包由 `.codex-plugin/plugin.json` 描述，技能目录为 `skills/`，Hook 清单为 `hooks/codex-hooks.json`。首次加载或 Hook 清单变更后，需要在 Codex 中打开 `/hooks` 审查并信任对应哈希；未信任时技能仍可读取，但 Hook 不会强制执行。

## 配置 Vault

插件不会把个人 Vault 路径写入 Git。优先在当前 Codex 进程配置：

```powershell
$env:OBSIDIAN_VAULT_PATH = "C:\path\to\your\vault"
$env:OBSIDIAN_SUITE_STATE_DIR = "$env:TEMP\obsidian-suite-state"
```

也可以从 Vault 根目录启动 Codex，让插件自动发现 `.obsidian/`。Vault 自有治理源文档应位于：

```text
<vault>/docs/FILE-ROUTING-GUIDE.md
<vault>/docs/FILE-CONTENT-SPEC.md
<vault>/docs/vault-policy.yaml
```

`doctor` 可能返回 `needs_setup`、`policy_missing`、`policy_invalid`、`projection_drift` 或 `ready`；非 `ready` 状态保持 capture-only，正式写入继续阻断。

```powershell
python hooks/doctor.py
```

## Codex 原生 Hook

| Hook | Codex 事件 | 作用 |
|---|---|---|
| `codex-pre-skill-marker` | `PreToolUse:Skill` | 显式调用 obsidian-suite 技能时发放一次性能力。 |
| `codex-pre-write-guard` | `PreToolUse:apply_patch` | 将 Codex patch 转换为治理校验，阻止越界、删除和缺少授权的 Vault 写入。 |
| `codex-post-write-processor` | `PostToolUse:apply_patch` | 记录成功写入，不自动执行分类、链接或归档。 |
| `codex-prompt-intent` | `UserPromptSubmit` | 识别捕获、保存和召回意图并给出下一步技能提示。 |
| `codex-stop-report` | `Stop` | 输出本会话 Vault 写入的只读摘要。 |

Hook 只覆盖 Codex 的 `apply_patch`、`Edit` 和 `Write` 事件；Shell 直接写文件不属于 Codex Hook 的强制边界。`OBSIDIAN_BYPASS_SKILL=1` 只可用于用户明确批准的旁路，并且必须记录旁路事件。

## 技能与边界

| 技能 | 用途 |
|---|---|
| `obsidian-suite:writing` | 创建带完整 frontmatter 的捕获：默认写入 `00-Inbox/unprocessed/`，用户显式指定正式 PARA 目标时直接创建到该目标。 |
| `obsidian-suite:lifecycle` | 对已接受的生命周期 manifest 执行分类和可回滚维护。 |
| `obsidian-suite:link` | 生成 backlink、wikilink 和 MOC 建议，并通过 manifest 应用。 |
| `obsidian-suite:recall` | 在有界读取预算内召回 canonical、related、freshness、conflict 和 gap 证据。 |
| `obsidian-suite:kepano-tools` | 路由 Defuddle、JSON Canvas、Bases、Obsidian CLI 和 Markdown 工具。 |
| `obsidian-suite:doctor` | 只读检查安装、Vault、策略、快照、状态和事务。 |

推荐捕获流程：

```text
capture -> classify -> validate -> canonical candidate / pending review
```

## 治理字段与稳定契约

机器策略由插件中的 `docs/vault-policy.yaml` 提供诊断投影，但正式 Vault 策略和治理源文档仍是事实来源。主要约束包括：

- `okm: timeless | dated | pointer`
- `okm=dated -> valid_until`
- `okm=pointer -> body wikilink`
- `status=archived -> 40-Archive/`
- `kind=plan -> 40-Archive/plans/ or .superpowers/`

```text
human-readable source of truth
machine-readable execution projection
configured vault
policy_version: 1
hard constraints block
advisory by default
event and manifest metadata
not note frontmatter

capability-scoped one-shot
there is no global TTL authorization
accept_manifest(manifest, capability)
drop_capability(capability, manifest_id, allowed_targets)
has_capability(capability, target, operation)

mark.py accept --capability <cap> --manifest-file <file>
mark.py drop --capability <cap> --manifest <id>
mark.py apply --manifest-file <file> [--backup-root <dir>]
mark.py verify --manifest-file <applied.json>
mark.py rollback --backup-root <dir> [--manifest <rollback-id>]

build_manifest
apply_manifest
verify_manifest
rollback_manifest
pre-image SHA-256
post-image SHA-256
backup
no direct maintenance writes
delete is unsupported
no implicit reorder
no implicit archive
unexpected drift

rollback_manifest is a low-level transaction API
does not consume rollback capability
host adapter
must not be called directly

reason, actor, target, and timestamp
bypass logging fails -> deny
reissue the capability
never delete an uncertain claim file
rollback refuses unexpected drift
```

正式写入是目标级、一次性的能力，不是全局 TTL 权限。生命周期和链接维护必须先接受带前置 SHA-256 的 manifest，再执行可回滚变更。

## Claude Code 兼容

仓库同时保留 `.claude-plugin/` 和 Claude Code 的 `hooks/hooks.json`，因此也可以由 Claude Code marketplace 安装；但 Codex 的安装入口、Hook 清单和本 README 的主验证路径是 `.codex-plugin/`、`hooks/codex-hooks.json` 和 `codex plugin ...`。

## 开发与验证

```powershell
py -3 -X utf8 -m unittest discover -s tests -p "test*.py" -v
py -3 -X utf8 -m compileall -q hooks tests
git diff --check
```

Codex 包契约和 Hook 测试：

```powershell
py -3 -X utf8 -m unittest tests.test_codex_package tests.test_codex_hooks -v
```

真实 Vault 测试必须显式 opt-in，并在前后比较 Vault 快照，确认 `vault_writes=0`。验证命令不会隐式 commit、push、移动、归档或删除 Vault 文件。

## End-to-end recall example

解析“recall the previous decision”，先读取 INDEX/MOC，再在 read budget 内返回 canonical、related、freshness、conflicts 和 gaps，并展示 source layers、ranking reasons 与快照摘要。召回是只读的，维护仍需用户接受 manifest。

## Rejected-operation example

如果 `apply_operation` 的目标未解析、越出 configured vault、发生 unexpected drift，或证据快照为 `partial`/`failed`，则拒绝操作并说明原因；不得自动 merge、archive、delete 或 reorder。任何接受的维护都必须经过 `verify_manifest`。
