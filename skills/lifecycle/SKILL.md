---
name: lifecycle
description: "笔记生命周期 hub：classify (PARA + OKM) + consolidate (合并/归档) + report (仪表盘) 三合一. Migrated from obsidian-classify + obsidian-consolidate + obsidian-report."
domain: PostToolUse:Write hook 已实现（仅记录写入 + Inbox 提示）；完整 classify/consolidate/report 由 agent 调本 skill
---

# obsidian-suite:lifecycle

**Hub 路由**：根据触发器决定走哪个子逻辑。

| Trigger | Routes To |
|---|---|
| agent 调本 skill（PostToolUse:Write hook 已实现，仅记录写入 + Inbox 提示） | **classify** 子逻辑 |
| agent 调本 skill（Stop hook 已实现，仅汇总） | **consolidate** 子逻辑 |
| 用户说"生成报告/仪表盘" / agent 调本 skill | **report** 子逻辑 |

> **触发前置（v0.2）**：写任何 vault 文件（含本 skill 生成的 `.consolidate-plan-*` / `.weekly-report-*` 建议/计划文件）前，先执行 `python "${CLAUDE_PLUGIN_ROOT}/hooks/lib/mark.py" drop` 落 marker，否则被 `pre-write-guard` deny。

---

## 子逻辑 1: classify

**触发域**: agent 调本 skill（PostToolUse:Write hook 已实现，仅记录写入 + Inbox 提示）。

**职责**:
1. 读新笔记内容
2. 判断 PARA（决策树见 <vault>/docs/FILE-ROUTING-GUIDE.md §1）：有截止→Projects / 长期→Areas / 主题→Resources / 过期→Archive
3. 判断 OKM：永恒→timeless / 时间戳→dated / 索引→pointer
4. 生成 tags(3-5) + summary(5句)
5. 校验 area ∈ <vault>/docs/area-registry.md；不在 → 按 area-registry.md「新增 area」流程先记 log.md 一条，再在 registry 追加（dry 检查），通过后才继续
6. confidence ≥ 0.7 → mv 到正式目录
7. confidence < 0.7 → 留 pending_review

**frontmatter 更新**:
```yaml
para: 10-Projects|20-Areas|30-Resources|40-Archive
area: <聚类名>
confidence: 0-1
okm: timeless|dated|pointer
kind: knowledge|decision|pointer|plan  # 知识层禁 change/evidence/log
valid_until: YYYY-MM-DD  # okm: dated 时必填，否则 pre-write-guard deny
```

**不做**: 不改正文 / 不建子目录 / 不删任何内容

**失败回退**: mv 失败 → 留 unprocessed，下次再试

---

## 子逻辑 2: consolidate

**触发域**: agent 调本 skill（Stop hook 已实现，仅汇总）。

**职责**:
1. 扫描本周新增笔记
2. 检测：重复主题 / 矛盾 / 可合并 / 应归档
3. 生成 dry_run 计划
4. 写到 `00-Inbox/pending_review/.consolidate-plan-YYYY-MM-DD.md`

**强制约束**:
- dry_run=true（不直接改 vault）
- 合并保留 .history/ 备份
- 删除操作列清单（人批准才执行）
- 跨 PARA 移动列清单（人批准才执行）

**不做**: 不直接执行 / 不改正式目录 / 不删任何内容

---

## 子逻辑 3: report

**触发域**: Stop hook（consolidate 之后）或用户说"生成报告"。

**职责**: 生成 vault 仪表盘：
1. **健康度**：总笔记 / PARA 分布 / OKM 分布 / avg confidence / 僵尸数
2. **本周活动**：新增 / agent 分类数 / consolidate 计划 / 待 review
3. **进化趋势**：本月 vs 上月
4. **知识保鲜巡检**（2026-08-01 起）：扫描全部笔记，列出：
   - 🔴 **过期项**：`okm: dated` 且 `valid_until < today`（含 dated 无 valid_until）
   - 🟠 **缺项**：dated 无 valid_until / 缺 `kind`（存量债）
   处置三选一：**刷新**（续期 valid_until）/ **取代**（建 supersedes 链标旧）/ **归档**（移 40-Archive 或删）

**输出**:
- 文件：`00-Inbox/processed/.weekly-report-YYYY-MM-DD.md`
- Chat：3-5 行摘要

**Chat 模板**:
```
📊 Vault Report (YYYY-MM-DD)
总 N (+M) | PARA P/A/R/Arc | OKM t%/d%/p%
avg confidence 0.XX | 僵尸 N
⏸ N 待review | ⏸ N 待批准 | ⚠️ N 过期
趋势：一句话
```

**不做**: 不改 vault / 不主动推送

---

## 关联
- 由 `obsidian-suite:writing` 触发 classify
- 在 Stop hook 串行：consolidate → report
- **Phase 2 实现**: hub hook 接管 PostToolUse:Write + Stop 事件路由
