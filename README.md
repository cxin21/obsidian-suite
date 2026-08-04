# obsidian-suite

面向 Claude Code 的受治理 Obsidian 知识库插件，提供笔记捕获、生命周期管理、链接建议、受限召回和可回滚维护能力。

## 核心保证

本插件坚持四条硬保证：

- **写入不污染**：先路由、校验和授权，再允许写入；不把未经审查的内容直接写入正式目录。
- **召回不误导**：区分 canonical、related、freshness、conflicts 和 gaps，并暴露证据来源与排序理由。
- **维护不失控**：生命周期、链接和回滚都先生成可审查 manifest，再由用户接受后执行。
- **可解释、可验证、可回滚**：所有关键操作记录策略、能力、目标、前后哈希和效果状态。

插件不自动创建、覆盖、移动、归档或删除用户的治理文档和正式笔记。

## 安装与首次运行

### 从 GitHub Marketplace 安装

将以下 marketplace 配置加入 Claude Code 的插件配置，然后启用插件：

```json
{
  "extraKnownMarketplaces": {
    "obsidian-suite-marketplace": {
      "source": {
        "source": "github",
        "repo": "cxin21/obsidian-suite"
      }
    }
  },
  "enabledPlugins": {
    "obsidian-suite@obsidian-suite-marketplace": true
  }
}
```

也可以使用 Claude Code CLI：

```powershell
claude plugin install obsidian-suite@obsidian-suite-marketplace
```

### 首装前置条件

- Claude Code 可以发现插件目录和 Hook 清单。
- 系统 `PATH` 中提供 Python 3，插件只使用 Python 标准库，不需要额外 Python 包。
- 从 Obsidian Vault 根目录启动 Claude Code，或设置 `OBSIDIAN_VAULT_PATH`。
- Vault 的人类可读治理源文档位于：
  - `<vault>/docs/FILE-ROUTING-GUIDE.md`
  - `<vault>/docs/FILE-CONTENT-SPEC.md`

插件安装本身不等于 Vault 已完成配置。首次运行会返回以下状态：

| 状态 | 行为 |
|---|---|
| `needs_setup` | 未发现 Vault；提示配置路径，正式写入保持阻断。 |
| `policy_missing` | Vault 存在但缺少 Vault 自有策略；只允许安全的临时 Inbox Capture。 |
| `policy_invalid` | 策略格式或约束无效；正式写入 fail-closed。 |
| `projection_drift` | 策略与治理源文档的契约摘要不一致；需要人工同步。 |
| `ready` | Vault、策略和治理源文档均满足约束，可以执行完整流程。 |

非 `ready` 状态统一使用 `capture_only` 模式，正式目录写入保持阻断。运行只读诊断：

```powershell
python hooks/doctor.py
```

诊断不会写入 Vault，且会报告 Hook 清单、VaultContext、PolicyContract、状态目录、未完成事务和受限快照信息。

## 策略与内容约束

机器可执行策略位于插件的 `docs/vault-policy.yaml`，但 Vault 中的治理文档仍是人类可读的事实来源。插件内置策略只能用于诊断和 Inbox 降级捕获，不能静默替代用户 Vault 的正式策略。

主要字段约束：

- `okm: timeless | dated | pointer`
- `kind: knowledge | decision | pointer | plan`
- `okm=dated` 必须提供绝对 ISO 日期格式的 `valid_until`
- `okm=pointer` 的正文必须包含 wikilink
- `status=archived` 只能位于 `40-Archive/`
- `kind=plan` 只能位于 `40-Archive/plans/` 或 `.superpowers/`
- 知识层路径拒绝 `change`、`evidence`、`log` 等运行记录内容

治理源文档与机器策略必须声明并匹配：

```text
contract_id
policy_version
policy_digest
source_role: projection
```

同一 `policy_version` 下只要 `policy_digest` 不同，也会被视为漂移，不能进入 `ready`。

## 四象限交互约束

四象限只作为事件和 manifest 元数据，不会创建新的 PARA 目录或笔记类型：

| 象限 | 行为 |
|---|---|
| 共同已知 | 直接执行明确范围，不重复询问。 |
| 我的未知、你的已知 | 只询问会改变结果的关键信息。 |
| 你的未知、我的已知 | 主动补充风险、替代路径和必要背景。 |
| 共同未知 | 把不确定点变成假设，并设计最小可验证实验。 |

## 能力与写入授权

正式写入不是全局 TTL 权限，而是一次性、目标级的能力。能力会绑定：

- capability、operation 和准确的目标路径；
- Vault 身份和当前策略摘要；
- 维护场景中的已接受 manifest；
- 对应的前置哈希和目标集合。

写作能力只允许在 `00-Inbox` 新建一次捕获，不授权编辑已有笔记，也不授权正式目录创建。示例：

```powershell
python hooks/lib/mark.py drop --capability writing --target <absolute-target>
```

维护能力必须先接受 manifest：

```powershell
python hooks/lib/mark.py accept --capability lifecycle --manifest-file MANIFEST.json
python hooks/lib/mark.py drop --capability lifecycle --manifest MANIFEST_ID
```

`link` 和 `rollback` 使用同样的接受、绑定和消费流程。旧的时间戳 marker 仅保留为 Inbox 新建的兼容路径，不是主要授权模型。

## Manifest 事务流程

生命周期或链接变更遵循以下顺序：

1. `build_manifest` 规范化 create/edit/move/restore 操作，拒绝越界和路径穿越，并记录前置 SHA-256。
2. 用户审查建议 manifest；主机适配器接受它，并为准确的目标集合授予一次能力。
3. `apply_manifest` 先创建同级备份和 manifest 副本，再执行确定性变更，并记录后置 SHA-256。
4. `verify_manifest` 校验认证记录、目标哈希和移动源状态。
5. 在得到新的回滚授权后，`rollback_manifest` 使用该 manifest 的备份恢复；若发现意外漂移则拒绝覆盖。

不支持删除操作。归档必须是显式的 manifest move/edit/restore 操作，不会由 Hook 隐式完成。普通 Claude `Write`、`Edit`、`MultiEdit` 的原子性取决于外部工具；插件能保证前置授权、后置观测和效果记录，不能把外部工具包装成完全原子事务。

## 子技能与 Hook

| 子技能 | 用途 |
|---|---|
| `obsidian-suite:writing` | 创建一条受治理的 Inbox 捕获。 |
| `obsidian-suite:lifecycle` | 提议并执行已接受的路由和生命周期 manifest。 |
| `obsidian-suite:link` | 提议并执行已接受的 backlink/MOC manifest。 |
| `obsidian-suite:recall` | 有界、只读的 canonical 和关联笔记召回。 |
| `obsidian-suite:kepano-tools` | 路由 Defuddle、JSON Canvas、Bases、Obsidian CLI 和 Obsidian Markdown 工具。 |

| Hook | 事件 | 行为 |
|---|---|---|
| `pre-skill-marker` | `PreToolUse:Skill` | 写入目标后发放明确范围的能力元数据。 |
| `pre-write-guard` | `PreToolUse:Write\|Edit\|MultiEdit` | 加载策略、校验内容并消费匹配的目标级能力。 |
| `prompt-intent` | `UserPromptSubmit` | 识别捕获、召回和四象限上下文，提供下一步提示。 |
| `post-write-processor` | `PostToolUse:Write\|Edit\|MultiEdit` | 按 mutation 记录实际效果；Write 还记录策略、路由、校验和有界维护指标。 |
| `stop-report` | `Stop` | 复用一次有界快照，输出只读的治理、召回、新鲜度、链接和冲突摘要。 |
| `doctor` | 显式 Skill/CLI | 只读检查安装、VaultContext、策略、快照、状态和事务。 |

Codex Hook 需要用户通过 `/hooks` 审核并信任对应哈希后才会运行。Shell 直接写文件不属于 Codex `apply_patch` 的 Hook 强制边界。

## 第二大脑运行闭环

召回流程先发现 `INDEX`/`MOC`，再返回受限的 canonical、related、freshness、conflicts 和 gaps。每条证据会展示来源层级和排序原因；读取预算为 3–8 条笔记，链接建议最多 5 条。

快照结果会明确标注 `complete`、`partial` 或 `failed`，并记录扫描文件数、读取字节数、耗时和快照摘要。`partial` 或 `failed` 只能作为证据缺口，不能被当作 canonical 结论。

一次召回的基本流程：

1. 从用户提示中解析 query、owner、kind、quadrant 和缺失上下文。
2. 读取相关 `INDEX`/`MOC`，在有界预算内检查 canonical 与 related 证据。
3. 检查新鲜度、冲突和未解析链接，再决定是否采纳结论。
4. 将链接、MOC、supersedes、freshness 等建议保持为只读提案；只有用户接受后，才转换为 manifest 并执行。

如果目标未解析、越出 Vault、仅存在于归档中却没有历史上下文，或形成重复/自链接，必须拒绝该 `apply_operation` 并说明原因。禁止自动合并、自动归档、自动删除和自动重排。

## 失败恢复与旁路

- 失败或不确定的维护操作保持未应用状态，或进入待回滚状态；不要删除不确定的 claim 文件。
- 验证或回滚遇到意外漂移时停止，不覆盖替代文件，也不复用无关备份。
- `OBSIDIAN_BYPASS_SKILL=1` 只允许用于用户明确批准的例外；旁路必须记录原因、操作者、目标和时间。
- 旁路日志无法写入时继续 fail-closed；旁路绝不静默。
- Stop 报告只读汇总 blocked、warned、bypassed 和 applied-manifest 事件。

## 配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `OBSIDIAN_VAULT_PATH` | 自动发现 | 逗号分隔的 Vault 根目录；未设置时向上查找 `.obsidian/`。 |
| `OBSIDIAN_POLICY_PATH` | `docs/vault-policy.yaml` | 注入策略路径，主要用于受控测试和部署。 |
| `OBSIDIAN_SUITE_STATE_DIR` | `~/.config/obsidian-suite` | 能力、manifest、事件和写入状态目录。 |
| `OBSIDIAN_BYPASS_SKILL` | 未设置 | 值为 `1` 时请求启用已审计的旁路。 |

## 开发与验证

在仓库根目录执行：

```powershell
python -m unittest discover -s tests -p "test*.py" -v
python -m compileall -q hooks tests
claude plugin validate --strict .claude-plugin/plugin.json
claude plugin validate --strict .claude-plugin/marketplace.json
git diff --check
```

真实 Vault 审计必须显式 opt-in，并且测试前后会比较 Vault 树摘要，确认没有写入：

```powershell
$env:OBSIDIAN_VAULT_PATH = "D:\ObsidianWorkSpace\workspace"
python -m unittest tests.integration.test_real_vault_audit -v
python -m unittest tests.integration.test_release_gates -v
```

如果只想检查当前插件包而不读取真实 Vault，可直接运行：

```powershell
python hooks/doctor.py
```

本项目不在验证命令中隐式 commit、push、移动、归档或删除 Vault 文件。

## 自动化契约锚点

下列英文术语是实现、技能文档和同步测试共用的稳定 API/协议名称；正文可以使用中文解释，但这些名称不能被翻译或改写：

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

End-to-end recall example
Rejected-operation example
apply_operation
verify_manifest
ranking reasons
source layers
automatic merge
automatic archive
automatic deletion
automatic reorder
four-quadrant
90% / 85% / 95%
```
