# obsidian-suite v0.2 设计：可配置 vault + 技能强制门禁

> 状态：设计已获用户确认（2026-08-01）· 待写实施计划
> 前置：[[2026-07-31-obsidian-suite-full-migration-design]]（v0.1 迁移，本设计在其上迭代）

## 1. 背景与问题

obsidian-suite v0.1 有两个结构性缺陷，阻碍它成为一个可上架的通用插件：

1. **vault 路径硬编码**（`hooks/pre-write-guard.py` L35-36）：
   ```python
   VAULT_MARKER_PATH = "ObsidianWorkSpace"
   VAULT_MARKER_WORKSPACE = "/workspace/"
   ```
   这是宿主机器的路径特征。别的用户装上不生效 → 不可上架。

2. **技能强制是弱门禁**：guard 只检查前 15 行有 `okm:` 字段。agent 可以手写 okm 指纹绕过，根本不调 `obsidian-suite:writing` skill → 用户在其它会话实测到"agent 直接 Write 没走技能"。

3. **hook 残缺**：`skills/{writing,lifecycle,link}/SKILL.md` 声称的 UserPromptSubmit / PostToolUse:Write / Stop hook 均未实现，只有 `pre-write-guard` 一个。

## 2. 决策（用户已确认）

| # | 决策 | 选择 |
|---|---|---|
| D1 | vault 路径配置机制 | **env + 自动发现**（`OBSIDIAN_VAULT_PATH` env 优先 → cwd 向上找 `.obsidian/`） |
| D2 | hook 设计范围 | **全部**（重设计 guard + 补 UserPromptSubmit / PostToolUse / Stop） |
| D3 | 技能强制强度 | **ECC 首触门禁**（skill 调用落 marker，TTL 5min，无 marker 的 vault Write/Edit/MultiEdit deny） |
| D4 | 实现结构 | **共享 Python lib + 聚焦脚本**（`hooks/lib/` + 每 hook 一脚本） |
| D5 | marker 落地方式 | **M1：PreToolUse:Skill hook 自动落**（⚠️ 需 spike 验证 Skill 工具触发；失败退化 M2） |
| D6 | matcher 范围 | `Write \| Edit \| MultiEdit` 都拦截（Edit/MultiEdit 靠 marker + 已存在文件指纹，跳过内容校验） |
| D7 | marker 语义 | TTL 时间窗（不单次消费）：调一次 skill，窗口内批量写入都放行 |
| D8 | state 故障 | fail-open：state 读失败 → marker 检查放行，内容校验兜底 |

## 3. 架构

### L0 配置层 `hooks/lib/config.py`

```python
resolve_vaults() -> list[str]:
    1. OBSIDIAN_VAULT_PATH env（逗号分隔多 vault）→ 用它
    2. 否则从 cwd 向上找含 `.obsidian/` 的目录 → vault 根
    3. 都没有 → []（所有 hook 放行，不打扰非 vault 工作）
is_vault_path(path) -> bool   # 规范化后前缀匹配任一 vault 根
vault_root_of(path) -> str|None
```

- `.obsidian/` 是 Obsidian 识别 vault 的原生信号（第一性原理）
- `OBSIDIAN_VAULT_PATH` 经 Claude Code settings.json `env` 块注入 hook 子进程
- 结果按进程 memo 一次

### L1 状态层 `hooks/lib/state.py`

```python
STATE_DIR           = $OBSIDIAN_SUITE_STATE_DIR 或 ~/.config/obsidian-suite
SKILL_MARKER_TTL    = $OBSIDIAN_SKILL_MARKER_TTL（默认 300s）
drop_skill_marker()      # H2 调用
has_valid_skill_marker() # H1 调用（now - marker_ts <= TTL）
log_write(path)          # H4 调用（有界 200 条）
load_state()/save_state()# 原子 tmp+rename、30min 不活跃过期、并发合并
```

- session key：`CLAUDE_CODE_SESSION_ID` → transcript path → cwd 逐级回退
- 子 agent 共享父 session marker（父调了 skill，子 agent 写放行；父没调，子 agent 被 deny 须自己调 skill）

### L2 Hook 层

`hooks/hooks.json`：

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Write|Edit|MultiEdit", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/pre-write-guard.py\"",   "id": "obsidian-suite:pre-write-guard" },
      { "matcher": "Skill",                 "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/pre-skill-marker.py\"", "id": "obsidian-suite:pre-skill-marker" }
    ],
    "UserPromptSubmit": [ { "matcher": "", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/prompt-intent.py\"", "id": "obsidian-suite:prompt-intent" } ],
    "PostToolUse":      [ { "matcher": "Write", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/post-write-processor.py\"", "id": "obsidian-suite:post-write-processor" } ],
    "Stop":             [ { "matcher": "", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/stop-report.py\"", "id": "obsidian-suite:stop-report" } ]
  }
}
```

**H1 `pre-write-guard.py`**（核心门禁）：
```
目标 = Write→file_path / Edit→file_path / MultiEdit→edits[].file_path
无目标在 vault 内 → allow
OBSIDIAN_BYPASS_SKILL==1 → allow
无有效 marker → deny("先调 Skill(obsidian-suite:writing)，落 marker(TTL 5min)后重试")
tool==Write 且 内容保鲜校验不过 → deny（纵深防御）
对每个 vault 目标 log_write → allow
```

**H2 `pre-skill-marker.py`**：`tool_input.skill == "obsidian-suite:writing"` → `drop_skill_marker()` → allow。

**H3 `prompt-intent.py`**（UserPromptSubmit）：prompt 含 `记一下/写个/保存/沉淀/笔记` → 注入 additionalContext 引导调 writing skill（提示非门禁）。

**H4 `post-write-processor.py`**（PostToolUse:Write）：`log_write()`；新笔记落 `00-Inbox/unprocessed/` → stderr 提示调 lifecycle。

**H5 `stop-report.py`**（Stop）：读 state 输出"本会话写入 N 个 vault 笔记 + 路径"，allow。

### L3 Skill / 文档反哺

| 文件 | 改动 |
|---|---|
| `skills/writing/SKILL.md` | 触发前置说明（skill 被调自动落 marker，之后写放行；不调直接写被 deny）+ 配置引用 |
| `skills/lifecycle/SKILL.md` | 触发域更新为 PostToolUse:Write 已实现（轻量提示），完整 classify 由 agent 调本 skill |
| `skills/link/SKILL.md` | 同上 |
| `README.md` | 安装 + 配置表 + 自动发现说明 + 5-hook 清单 |

## 4. 降级链（fail-safe）

```
state 读失败        → marker fail-open（allow）+ 内容校验兜底（仅 Write）
config 无 vault     → [] → 全部 allow
hook 脚本异常       → try/except → exit 0 allow
JSON parse error    → allow
OBSIDIAN_BYPASS_SKILL=1 → 全放行
```

## 5. 文件清单

改（5）：`hooks/hooks.json`、`hooks/pre-write-guard.py`、`skills/{writing,lifecycle,link}/SKILL.md`、`README.md`
新（9）：`hooks/{pre-skill-marker,prompt-intent,post-write-processor,stop-report}.py`、`hooks/lib/{__init__,config,state,guard}.py`、`tests/`（unit + hook + fixtures）

## 6. 测试

- **单元**：config（env 优先/自动发现/多 vault/边界）、state（marker 落点/TTL/原子写/并发合并/有界）、guard（迁移现有 12 用例）
- **Hook 集成**（JSON fixture 喂 stdin）：无 marker 新建→deny / 调 skill→allow / Edit 无 marker→deny / MultiEdit→deny / TTL 过期→deny / 非 vault→allow / 绕过 env→allow / 多 vault 命中→gate

## 7. 风险与 YAGNI

- **头号风险**：`PreToolUse:Skill` 是否触发。实施第一步先 spike 验证 M1，失败退化 M2（skill 文档指示跑 mark 命令）。
- 不做：多插件实例协调、跨 vault 同步、UI、自动归档 cron。
- 兼容：`OBSIDIAN_BYPASS_SKILL=1` 保留。
