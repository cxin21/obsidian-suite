# obsidian-suite v0.2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 obsidian-suite 升级为可上架插件：vault 路径可配置（env + `.obsidian/` 自动发现）+ 技能强制门禁（skill 调用落 marker，无 marker 的 vault Write/Edit/MultiEdit 被 deny）+ 补齐 5 个 hook。

**Architecture:** 三层——`hooks/lib/`（config 配置解析 / state 状态层 / guard 内容保鲜校验）+ 5 个聚焦 hook 脚本 + hooks.json 注册。skill 被调时 `pre-skill-marker` 落 TTL marker；`pre-write-guard` 无 marker 即 deny；PostToolUse/Stop 做轻量日志与提示。

**Tech Stack:** Python 3（stdlib only，unittest 测试，零第三方依赖）、Claude Code hooks.json。

**Spec:** `docs/superpowers/specs/2026-08-01-obsidian-suite-v0.2-design.md`

## Global Constraints

- 插件根 = `${CLAUDE_PLUGIN_ROOT}`（运行时由 Claude Code 注入）。所有 hooks.json `command` 用 `python "${CLAUDE_PLUGIN_ROOT}/hooks/<script>.py"`，`timeout: 10`。
- 零第三方依赖：lib + hooks 只用 stdlib（`json/os/sys/time/hashlib`）；测试用 `unittest`。
- vault 解析优先级（设计 D1）：`OBSIDIAN_VAULT_PATH` env（逗号分隔）→ cwd 向上找 `.obsidian/` → 空列表。
- marker 语义（设计 D7）：TTL 时间窗（默认 300s，`OBSIDIAN_SKILL_MARKER_TTL` 覆盖），不单次消费。
- matcher（设计 D6）：`Write|Edit|MultiEdit` 都拦。
- 降级（设计 D8/§4）：state 读失败 → marker 检查 fail-open（allow）；hook 脚本异常 → try/except → exit 0 allow；`OBSIDIAN_BYPASS_SKILL=1` → 全放行。
- 删除 `pre-write-guard.py` 中硬编码的 `VAULT_MARKER_PATH="ObsidianWorkSpace"` / `VAULT_MARKER_WORKSPACE="/workspace/"`。
- 不自动 git commit/push（用户未要求）。
- 测试运行命令（插件根执行）：`python -m unittest discover -s tests -t .`

---

### Task 1: Spike — 验证 `PreToolUse:Skill` 是否触发（M1）

**Files:**
- Create: `hooks/probe-skill.py`（临时探针，验证后删除）
- Modify: `hooks/hooks.json`（临时加一条 `matcher: "Skill"` 探针，验证后移除）
- Create: `tests/fixtures/spike-result.txt`（记录决策）

**Interfaces:**
- Produces: `spike-result.txt` 含一行 `M1_OK` 或 `M1_FAIL`（决定 Task 5 用 M1 还是 M2）。

- [ ] **Step 1: 写探针脚本**

`hooks/probe-skill.py`:
```python
#!/usr/bin/env python3
"""临时探针：记录 PreToolUse:Skill 是否被触发。验证后删除。"""
import json, os, sys, time

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    skill = (data.get("tool_input") or {}).get("skill", "")
    os.makedirs("tests/fixtures", exist_ok=True)
    with open("tests/fixtures/spike-result.txt", "a", encoding="utf-8") as f:
        f.write(f"{time.time()} skill={skill}\n")
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: 在 hooks.json 临时注册探针**

在 `hooks/hooks.json` 的 `PreToolUse` 数组里临时加一条（放在最前）：
```json
{ "matcher": "Skill", "hooks": [ { "type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/probe-skill.py\"", "timeout": 10 } ], "id": "obsidian-suite:probe-skill" }
```

- [ ] **Step 3: 真调一次 skill**

用 `Skill` 工具调用 `obsidian-suite:writing`，然后读 `tests/fixtures/spike-result.txt`。
Expected: 文件出现一行 `skill=obsidian-suite:writing`。

- [ ] **Step 4: 判定**

- 有记录 → 在 `spike-result.txt` 写 `M1_OK`，Task 5 走 M1。
- 无记录 → 写 `M1_FAIL`，Task 5 走 M2（writing SKILL.md 指示 agent 先跑 `python "${CLAUDE_PLUGIN_ROOT}/hooks/lib/mark.py" drop`，M2 的 `mark.py` 在 Task 5 实现）。

- [ ] **Step 5: 清场**

删除 `hooks/probe-skill.py`，从 `hooks/hooks.json` 移除临时探针条目（恢复为只有 pre-write-guard 一条 PreToolUse）。

- [ ] **Step 6: 验证 + 记录**

`python -c "import json;json.load(open('hooks/hooks.json'))"` 无报错；`spike-result.txt` 首行是 `M1_OK` 或 `M1_FAIL`。在 task report 里写明决策。

---

### Task 2: L0 配置层 `hooks/lib/config.py`

**Files:**
- Create: `hooks/lib/__init__.py`
- Create: `hooks/lib/config.py`
- Test: `tests/unit/test_config.py`

**Interfaces:**
- Produces:
  - `resolve_vaults() -> list[str]`（进程级 memo）
  - `is_vault_path(path: str) -> bool`
  - `vault_root_of(path: str) -> str | None`
  - `reset_cache() -> None`（测试用）

- [ ] **Step 1: 写失败测试**

`tests/unit/test_config.py`:
```python
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import config

class ConfigTest(unittest.TestCase):
    def setUp(self):
        config.reset_cache()
        self._env = os.environ.get("OBSIDIAN_VAULT_PATH")
        os.environ.pop("OBSIDIAN_VAULT_PATH", None)

    def tearDown(self):
        config.reset_cache()
        if self._env is None:
            os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        else:
            os.environ["OBSIDIAN_VAULT_PATH"] = self._env

    def test_env_priority(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA"
        self.assertEqual(config.resolve_vaults(), ["C:/vaultA"])

    def test_env_multi_vault(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA,D:/vaultB"
        self.assertEqual(config.resolve_vaults(), ["C:/vaultA", "D:/vaultB"])

    def test_auto_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".obsidian"))
            os.chdir(tmp)
            self.assertEqual(config.resolve_vaults(), [tmp.replace("\\", "/")])

    def test_no_vault_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            self.assertEqual(config.resolve_vaults(), [])

    def test_is_vault_path_membership(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA"
        self.assertTrue(config.is_vault_path("C:/vaultA/note.md"))
        self.assertTrue(config.is_vault_path("C:/vaultA"))
        self.assertFalse(config.is_vault_path("C:/vaultB/note.md"))
        self.assertFalse(config.is_vault_path(""))

    def test_vault_root_of(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA"
        self.assertEqual(config.vault_root_of("C:/vaultA/20-Areas/x.md"), "C:/vaultA")
        self.assertIsNone(config.vault_root_of("C:/other/x.md"))

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd "C:/Users/11245/.claude/plugins/obsidian-suite" && python -m unittest tests.unit.test_config -v`
Expected: FAIL（`ModuleNotFoundError`）。

- [ ] **Step 3: 实现**

`hooks/lib/__init__.py`（空文件）。

`hooks/lib/config.py`:
```python
"""Vault 路径解析：OBSIDIAN_VAULT_PATH env → cwd 向上找 .obsidian/ → 空。"""
import os

_vaults_cache = None

def _normalize(p):
    return os.path.abspath(os.path.expanduser(p)).replace("\\", "/").rstrip("/")

def reset_cache():
    global _vaults_cache
    _vaults_cache = None

def resolve_vaults():
    global _vaults_cache
    if _vaults_cache is not None:
        return _vaults_cache
    env_val = os.environ.get("OBSIDIAN_VAULT_PATH", "").strip()
    if env_val:
        _vaults_cache = [_normalize(p) for p in env_val.split(",") if p.strip()]
        return _vaults_cache
    discovered = _discover_from_cwd()
    _vaults_cache = [discovered] if discovered else []
    return _vaults_cache

def _discover_from_cwd():
    cur = os.path.abspath(os.getcwd())
    while True:
        if os.path.isdir(os.path.join(cur, ".obsidian")):
            return _normalize(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent

def is_vault_path(path):
    if not path:
        return False
    normalized = _normalize(path)
    for vault in resolve_vaults():
        if normalized == vault or normalized.startswith(vault + "/"):
            return True
    return False

def vault_root_of(path):
    if not path:
        return None
    normalized = _normalize(path)
    for vault in resolve_vaults():
        if normalized == vault or normalized.startswith(vault + "/"):
            return vault
    return None
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.unit.test_config -v`
Expected: 7 个测试全 PASS。

- [ ] **Step 5: 全量回归**

Run: `python -m unittest discover -s tests -t .`
Expected: 无失败（当前仅 test_config）。

- [ ] **Step 6: Commit**

```bash
cd "C:/Users/11245/.claude/plugins/obsidian-suite"
git add hooks/lib/__init__.py hooks/lib/config.py tests/unit/test_config.py
git commit -m "feat(obsidian-suite): config layer — vault path via env + .obsidian auto-discovery"
```
> 若用户尚未授权 commit，跳过并注明。

---

### Task 3: L1 状态层 `hooks/lib/state.py`

**Files:**
- Create: `hooks/lib/state.py`
- Test: `tests/unit/test_state.py`

**Interfaces:**
- Consumes: 无（独立）。
- Produces:
  - `drop_skill_marker() -> bool`
  - `has_valid_skill_marker() -> bool`（读失败返回 True，fail-open）
  - `log_write(path: str) -> bool`（有界 200 条）
  - `load_state() -> dict`
  - `save_state(state: dict) -> bool`
  - `set_state_dir(dir: str) -> None`（测试用；STATE_DIR 惰性读取）

- [ ] **Step 1: 写失败测试**

`tests/unit/test_state.py`:
```python
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import state

class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        state.set_state_dir(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_drop_then_valid(self):
        state.drop_skill_marker()
        self.assertTrue(state.has_valid_skill_marker())

    def test_expired_marker(self):
        state.drop_skill_marker()
        state.SKILL_MARKER_TTL = -1
        self.assertFalse(state.has_valid_skill_marker())
        state.SKILL_MARKER_TTL = 300

    def test_log_write_bounded(self):
        for i in range(250):
            state.log_write(f"note-{i}.md")
        d = state.load_state()
        self.assertEqual(len(d["writes"]), 200)
        self.assertEqual(d["writes"][-1]["path"], "note-249.md")

    def test_save_load_roundtrip(self):
        self.assertTrue(state.drop_skill_marker())
        d = state.load_state()
        self.assertIn("skill_marker_at", d)

    def test_state_corruption_fail_open(self):
        import json
        with open(state._state_file(), "w", encoding="utf-8") as f:
            f.write("{broken json")
        self.assertTrue(state.has_valid_skill_marker())

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.unit.test_state -v`
Expected: FAIL（ModuleNotFoundError）。

- [ ] **Step 3: 实现**

`hooks/lib/state.py`:
```python
"""Per-session skill marker + write log。原子写、有界、TTL。"""
import hashlib, json, os, time

_STATE_DIR = os.environ.get("OBSIDIAN_SUITE_STATE_DIR") or os.path.join(
    os.path.expanduser("~"), ".config", "obsidian-suite")
SKILL_MARKER_TTL = float(os.environ.get("OBSIDIAN_SKILL_MARKER_TTL", "300"))
SESSION_TIMEOUT = 30 * 60
MAX_WRITES = 200

def set_state_dir(d):
    global _STATE_DIR
    _STATE_DIR = d

def _session_key():
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CLAUDE_SESSION_ID") or ""
    if sid:
        return "sid-" + hashlib.sha256(sid.encode("utf-8")).hexdigest()[:16]
    tx = os.environ.get("CLAUDE_TRANSCRIPT_PATH") or ""
    if tx:
        return "tx-" + hashlib.sha256(os.path.abspath(tx).lower().encode("utf-8")).hexdigest()[:16]
    return "cwd-" + hashlib.sha256(os.path.abspath(os.getcwd()).lower().encode("utf-8")).hexdigest()[:16]

def _state_file():
    return os.path.join(_STATE_DIR, "state-" + _session_key() + ".json")

def load_state():
    sf = _state_file()
    try:
        if os.path.exists(sf):
            with open(sf, encoding="utf-8") as f:
                state = json.load(f)
            if time.time() - state.get("last_active", 0) > SESSION_TIMEOUT:
                try:
                    os.remove(sf)
                except OSError:
                    pass
                return {"skill_marker_at": 0, "writes": [], "last_active": time.time()}
            return state
    except Exception:
        pass
    return {"skill_marker_at": 0, "writes": [], "last_active": time.time()}

def save_state(state):
    sf = _state_file()
    try:
        os.makedirs(_STATE_DIR, exist_ok=True)
        state["last_active"] = time.time()
        tmp = sf + ".tmp." + str(os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, sf)
        return True
    except Exception:
        return False

def drop_skill_marker():
    state = load_state()
    state["skill_marker_at"] = time.time()
    return save_state(state)

def has_valid_skill_marker():
    try:
        state = load_state()
        ts = state.get("skill_marker_at", 0)
        return (time.time() - ts) <= SKILL_MARKER_TTL
    except Exception:
        return True  # fail-open

def log_write(path):
    state = load_state()
    writes = state.get("writes", [])
    writes.append({"path": path, "at": time.time()})
    state["writes"] = writes[-MAX_WRITES:]
    return save_state(state)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.unit.test_state -v`
Expected: 5 个测试全 PASS。

- [ ] **Step 5: 全量回归**

Run: `python -m unittest discover -s tests -t .`
Expected: 无失败。

- [ ] **Step 6: Commit**

```bash
git add hooks/lib/state.py tests/unit/test_state.py
git commit -m "feat(obsidian-suite): state layer — TTL skill marker + bounded write log"
```

---

### Task 4: L2 内容保鲜校验 `hooks/lib/guard.py`

**Files:**
- Create: `hooks/lib/guard.py`
- Test: `tests/unit/test_guard.py`

**Interfaces:**
- Consumes: 无。
- Produces: `check_freshness(content: str, file_path: str) -> tuple[bool, str]`（(ok, reason)；ok=True 时 reason=""）。

- [ ] **Step 1: 写失败测试**（迁移现有 12 用例）

`tests/unit/test_guard.py`:
```python
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import guard

def w(fm, body="body"):
    return "---\n" + fm + "\n---\n" + body

class GuardTest(unittest.TestCase):
    def test_okm_missing(self):
        ok, _ = guard.check_freshness("no frontmatter", "10-Projects/x/a.md")
        self.assertFalse(ok)

    def test_kind_missing_knowledge_layer(self):
        ok, _ = guard.check_freshness(w("okm: dated\nvalid_until: 2026-12-01"), "20-Areas/x/a.md")
        self.assertFalse(ok)

    def test_kind_placeholder_value(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: knowledge|decision|pointer|plan\nvalid_until: 2026-12-01"), "20-Areas/x/a.md")
        self.assertFalse(ok)

    def test_dated_without_valid_until(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: decision"), "20-Areas/x/a.md")
        self.assertFalse(ok)

    def test_operational_kind_change(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: change\nvalid_until: 2026-12-01"), "10-Projects/x/a.md")
        self.assertFalse(ok)

    def test_operational_kind_evidence(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: evidence\nvalid_until: 2026-12-01"), "10-Projects/x/a.md")
        self.assertFalse(ok)

    def test_plan_outside_allowed(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: plan\nvalid_until: 2026-12-01"), "10-Projects/x/plan.md")
        self.assertFalse(ok)

    def test_plan_in_archive_ok(self):
        ok, reason = guard.check_freshness(w("okm: dated\nkind: plan\nvalid_until: 2026-12-01"), "40-Archive/plans/p.md")
        self.assertTrue(ok, reason)

    def test_inbox_kind_not_required(self):
        ok, reason = guard.check_freshness(w("okm: dated"), "00-Inbox/processed/x.md")
        self.assertTrue(ok, reason)

    def test_valid_knowledge_note(self):
        ok, reason = guard.check_freshness(w("okm: dated\nkind: knowledge\nvalid_until: 2026-12-01"), "30-Resources/x.md")
        self.assertTrue(ok, reason)

    def test_timeless_no_valid_until_ok(self):
        ok, reason = guard.check_freshness(w("okm: timeless\nkind: knowledge"), "20-Areas/x/a.md")
        self.assertTrue(ok, reason)

    def test_root_file_only_okm(self):
        ok, reason = guard.check_freshness(w("okm: pointer"), "log.md")
        self.assertTrue(ok, reason)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.unit.test_guard -v`
Expected: FAIL（ModuleNotFoundError）。

- [ ] **Step 3: 实现**

`hooks/lib/guard.py`:
```python
"""内容保鲜校验（知识层 frontmatter 规则）。"""
import re

VALID_KINDS = ("knowledge", "decision", "pointer", "plan")
OPERATIONAL_KINDS = ("change", "evidence", "log")
KNOWLEDGE_LAYER_DIRS = ("10-Projects/", "20-Areas/", "30-Resources/")
PLAN_ALLOWED_PATHS = ("40-Archive/plans/", ".superpowers/")
FRONTMATTER_LINES = 15

def parse_frontmatter(content):
    result = {}
    if not content:
        return result
    lines = content.split("\n")
    if not lines or lines[0].strip() != "---":
        return result
    for line in lines[1:]:
        if line.strip() == "---":
            break
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, _, val = stripped.partition(":")
        val = val.strip()
        if val.startswith(("[", "|", ">", "-")):
            continue
        result[key.strip().lower()] = val.strip("\"'")
    return result

def _has_okm(content):
    if not content:
        return False
    head = "\n".join(content.split("\n")[:FRONTMATTER_LINES])
    return bool(re.search(r"^okm:", head, flags=re.MULTILINE))

def check_freshness(content, file_path):
    file_path = file_path.replace("\\", "/")
    if not _has_okm(content):
        return False, "vault 写入必须走 obsidian-suite:writing skill（自动补 frontmatter）。当前内容缺 okm 字段。"
    fm = parse_frontmatter(content)
    kind = fm.get("kind", "").strip()
    okm = fm.get("okm", "").strip().lower()
    valid_until = fm.get("valid_until", "").strip()
    is_knowledge = any(d in file_path for d in KNOWLEDGE_LAYER_DIRS)
    if is_knowledge and not kind:
        return False, "知识保鲜规范：知识层笔记 frontmatter 必须含 `kind`（knowledge|decision|pointer|plan）。"
    if is_knowledge and okm == "dated" and not valid_until:
        return False, "知识保鲜规范：`okm: dated` 必须带 `valid_until: YYYY-MM-DD`。"
    if is_knowledge and kind not in VALID_KINDS:
        return False, f"知识保鲜规范：`kind` 必须是 {'|'.join(VALID_KINDS)} 之一，当前为 '{kind}'。"
    if kind in OPERATIONAL_KINDS:
        if any(d in file_path for d in KNOWLEDGE_LAYER_DIRS):
            hint = "项目 git / CHANGES.md" if kind in ("change", "log") else "项目 test-report/"
            return False, f"知识保鲜规范：知识层禁止 `kind: {kind}`。{kind} 属操作/事件内容，去{hint}。"
    if kind == "plan" and not any(p in file_path for p in PLAN_ALLOWED_PATHS):
        return False, "知识保鲜规范：`kind: plan` 只允许落到 40-Archive/plans/ 或 .superpowers/。"
    return True, ""
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.unit.test_guard -v`
Expected: 12 个测试全 PASS。

- [ ] **Step 5: 全量回归**

Run: `python -m unittest discover -s tests -t .`
Expected: 无失败。

- [ ] **Step 6: Commit**

```bash
git add hooks/lib/guard.py tests/unit/test_guard.py
git commit -m "feat(obsidian-suite): guard layer — content freshness checks (migrated from pre-write-guard)"
```

---

### Task 5: H2 `pre-skill-marker.py` + H3 `prompt-intent.py`

**Files:**
- Create: `hooks/pre-skill-marker.py`
- Create: `hooks/prompt-intent.py`
- Test: `tests/hook/test_marker_hook.py`

**Interfaces:**
- Consumes: Task 1 的 spike 决策；`state.drop_skill_marker`。
- Produces: `pre-skill-marker` 对 `obsidian-suite:writing` 调用落 marker；`prompt-intent` 命中关键词时输出 additionalContext。

- [ ] **Step 1: 写失败测试**

`tests/hook/test_marker_hook.py`:
```python
import json, glob, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import tests.helpers as h

class MarkerHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = {"OBSIDIAN_VAULT_PATH": "C:/vault", "OBSIDIAN_SUITE_STATE_DIR": self._tmp.name}

    def tearDown(self):
        self._tmp.cleanup()

    def _marker_present(self):
        for f in glob.glob(os.path.join(self._tmp.name, "*.json")):
            d = json.load(open(f, encoding="utf-8"))
            if d.get("skill_marker_at", 0) > 0:
                return True
        return False

    def test_writing_skill_drops_marker(self):
        h.run_hook("pre-skill-marker.py", {"tool_name": "Skill", "tool_input": {"skill": "obsidian-suite:writing"}}, self._env)
        self.assertTrue(self._marker_present())

    def test_other_skill_no_marker(self):
        h.run_hook("pre-skill-marker.py", {"tool_name": "Skill", "tool_input": {"skill": "obsidian-suite:lifecycle"}}, self._env)
        self.assertFalse(self._marker_present())

    def test_prompt_intent_hits(self):
        r = h.run_hook("prompt-intent.py", {"prompt": "记一下这个想法"}, self._env)
        out = json.loads(r.stdout)
        self.assertIn("additionalContext", out["hookSpecificOutput"])

    def test_prompt_intent_miss(self):
        r = h.run_hook("prompt-intent.py", {"prompt": "帮我写代码"}, self._env)
        out = json.loads(r.stdout)
        self.assertNotIn("hookSpecificOutput", out)

if __name__ == "__main__":
    unittest.main()
```

> 若 Task 1 spike 是 M1_FAIL：把 `test_writing_skill_drops_marker` 改为直接测 `python hooks/lib/mark.py drop` 后 `_marker_present()` 为 True。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.hook.test_marker_hook -v`
Expected: FAIL（ModuleNotFoundError）。

- [ ] **Step 3: 实现（M1 路径）**

`hooks/pre-skill-marker.py`:
```python
#!/usr/bin/env python3
"""PreToolUse:Skill → obsidian-suite:writing 被调时落 skill marker。"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import state

WRITING_SKILL = "obsidian-suite:writing"

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    skill = (data.get("tool_input") or {}).get("skill", "")
    if skill == WRITING_SKILL:
        state.drop_skill_marker()
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
```

`hooks/prompt-intent.py`:
```python
#!/usr/bin/env python3
"""UserPromptSubmit → 命中写作意图关键词时注入引导（提示非门禁）。"""
import json, sys

KEYWORDS = ("记一下", "写个", "写一篇", "保存", "沉淀", "笔记")
CONTEXT = ("用户想写 Obsidian 笔记。请优先调 Skill(obsidian-suite:writing)（会自动落 marker，"
           "之后的 vault 写入才会被放行）。")

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    prompt = data.get("prompt") or ""
    if any(k in prompt for k in KEYWORDS):
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit", "additionalContext": CONTEXT}}))
        return 0
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
```

> M2 备用（仅 spike=M1_FAIL 时）：创建 `hooks/lib/mark.py`，支持 `drop`/`status` 子命令，`drop` 调 `state.drop_skill_marker()`；writing SKILL.md 加"读完先跑 `python "${CLAUDE_PLUGIN_ROOT}/hooks/lib/mark.py" drop`"。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.hook.test_marker_hook -v`
Expected: 4 个测试全 PASS。

- [ ] **Step 5: 全量回归**

Run: `python -m unittest discover -s tests -t .`
Expected: 无失败。

- [ ] **Step 6: Commit**

```bash
git add hooks/pre-skill-marker.py hooks/prompt-intent.py tests/hook/test_marker_hook.py
git commit -m "feat(obsidian-suite): skill-marker + prompt-intent hooks"
```

---

### Task 6: H1 `pre-write-guard.py` v2（marker 门禁）

**Files:**
- Modify: `hooks/pre-write-guard.py`（整体重写）
- Create: `tests/helpers.py`
- Test: `tests/hook/test_guard_hook.py`

**Interfaces:**
- Consumes: `config.is_vault_path`、`state.has_valid_skill_marker`、`state.log_write`、`guard.check_freshness`。
- Produces: PreToolUse deny/allow 决策（stdin JSON → stdout JSON）。

- [ ] **Step 1: 写失败测试**

`tests/helpers.py`:
```python
import json, os, subprocess, sys

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

def run_hook(script_name, payload, env_extra=None):
    env = dict(os.environ)
    env["CLAUDE_PLUGIN_ROOT"] = PLUGIN_ROOT
    if env_extra:
        env.update(env_extra)
    script = os.path.join(PLUGIN_ROOT, "hooks", script_name)
    r = subprocess.run([sys.executable, script], input=json.dumps(payload),
                       capture_output=True, text=True, env=env)
    return r

def decision(r):
    try:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    except Exception:
        return "allow"
```

`tests/hook/test_guard_hook.py`:
```python
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import tests.helpers as h

W = {"tool_name": "Write", "tool_input": {"file_path": "C:/vault/20-Areas/x/new.md",
    "content": "---\nokm: dated\nkind: knowledge\nvalid_until: 2026-12-01\n---\nbody"}}
E = {"tool_name": "Edit", "tool_input": {"file_path": "C:/vault/20-Areas/x/new.md",
    "old_string": "a", "new_string": "b"}}
ME = {"tool_name": "MultiEdit", "tool_input": {"edits": [
    {"file_path": "C:/vault/10-Projects/x/a.md", "old_string": "x", "new_string": "y"}]}}

class GuardHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = {"OBSIDIAN_VAULT_PATH": "C:/vault", "OBSIDIAN_SUITE_STATE_DIR": self._tmp.name}

    def tearDown(self):
        self._tmp.cleanup()

    def test_write_without_marker_denied(self):
        r = h.run_hook("pre-write-guard.py", W, self._env)
        self.assertEqual(h.decision(r), "deny")

    def test_write_after_skill_allowed(self):
        h.run_hook("pre-skill-marker.py", {"tool_name": "Skill", "tool_input": {"skill": "obsidian-suite:writing"}}, self._env)
        r = h.run_hook("pre-write-guard.py", W, self._env)
        self.assertEqual(h.decision(r), "allow")

    def test_edit_without_marker_denied(self):
        r = h.run_hook("pre-write-guard.py", E, self._env)
        self.assertEqual(h.decision(r), "deny")

    def test_multiedit_without_marker_denied(self):
        r = h.run_hook("pre-write-guard.py", ME, self._env)
        self.assertEqual(h.decision(r), "deny")

    def test_non_vault_allowed(self):
        payload = {"tool_name": "Write", "tool_input": {"file_path": "C:/other/x.md", "content": "no okm"}}
        r = h.run_hook("pre-write-guard.py", payload, self._env)
        self.assertEqual(h.decision(r), "allow")

    def test_bypass_env_allowed(self):
        env = dict(self._env); env["OBSIDIAN_BYPASS_SKILL"] = "1"
        r = h.run_hook("pre-write-guard.py", W, env)
        self.assertEqual(h.decision(r), "allow")

    def test_marker_after_skill_writes_logged(self):
        h.run_hook("pre-skill-marker.py", {"tool_name": "Skill", "tool_input": {"skill": "obsidian-suite:writing"}}, self._env)
        h.run_hook("pre-write-guard.py", W, self._env)
        state_file = os.path.join(self._tmp.name, os.listdir(self._tmp.name)[0])
        self.assertIn("C:/vault/20-Areas/x/new.md", open(state_file, encoding="utf-8").read())

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.hook.test_guard_hook -v`
Expected: FAIL（现有 guard 只拦 okm，`test_write_without_marker_denied` 会 allow；且硬编码路径不认 `C:/vault`）。

- [ ] **Step 3: 重写实现**

`hooks/pre-write-guard.py`（整体替换，删硬编码）:
```python
#!/usr/bin/env python3
"""obsidian-suite hub hook: skill-marker 门禁 + 内容保鲜（纵深防御）。

PreToolUse:Write|Edit|MultiEdit → vault 路径无有效 skill marker 则 deny。
Write 额外跑 guard.check_freshness（有完整 content）。
"""
import json, os, sys

_HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HOOKS, "lib"))
import config, guard, state

BYPASS_ENV = "OBSIDIAN_BYPASS_SKILL"

def _targets(tool_name, tool_input):
    if tool_name == "Write":
        return [tool_input.get("file_path", "")]
    if tool_name == "Edit":
        return [tool_input.get("file_path", "")]
    if tool_name == "MultiEdit":
        return [e.get("file_path", "") for e in (tool_input.get("edits") or [])]
    return []

def _deny(reason):
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
        "permissionDecision": "deny", "permissionDecisionReason": reason}})

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    if os.environ.get(BYPASS_ENV) == "1":
        sys.stdout.write(raw); return 0
    tool_input = data.get("tool_input") or {}
    tool_name = (data.get("tool_name") or "").lower()
    tool_name = {"write": "Write", "edit": "Edit", "multiedit": "MultiEdit"}.get(tool_name, tool_name)
    targets = _targets(tool_name, tool_input)
    vault_targets = [t for t in targets if t and config.is_vault_path(t)]
    if not vault_targets:
        sys.stdout.write(raw); return 0
    if not state.has_valid_skill_marker():
        sys.stdout.write(_deny(
            "vault 写入必须先调 Skill(obsidian-suite:writing)（自动落 marker，TTL 默认 5 分钟）。"
            "请取消当前 Write/Edit，调技能后重试。绕过：OBSIDIAN_BYPASS_SKILL=1。"))
        return 0
    if tool_name == "Write":
        content = tool_input.get("content") or ""
        ok, reason = guard.check_freshness(content, vault_targets[0])
        if not ok:
            sys.stdout.write(_deny(reason)); return 0
    for t in vault_targets:
        state.log_write(t)
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.hook.test_guard_hook -v`
Expected: 7 个测试全 PASS。

- [ ] **Step 5: 全量回归**

Run: `python -m unittest discover -s tests -t .`
Expected: 无失败。

- [ ] **Step 6: Commit**

```bash
git add hooks/pre-write-guard.py tests/helpers.py tests/hook/test_guard_hook.py
git commit -m "feat(obsidian-suite): pre-write-guard v2 — skill-marker gate + content backstop, configurable vault"
```

---

### Task 7: H4 `post-write-processor.py` + H5 `stop-report.py`

**Files:**
- Create: `hooks/post-write-processor.py`
- Create: `hooks/stop-report.py`
- Test: `tests/hook/test_post_stop.py`

**Interfaces:**
- Consumes: `config.is_vault_path`、`state.log_write`、`state.load_state`。
- Produces: PostToolUse 日志 + Inbox 提示；Stop 会话报告（stderr）。

- [ ] **Step 1: 写失败测试**

`tests/hook/test_post_stop.py`:
```python
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import tests.helpers as h

class PostStopTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = {"OBSIDIAN_VAULT_PATH": "C:/vault", "OBSIDIAN_SUITE_STATE_DIR": self._tmp.name}

    def tearDown(self):
        self._tmp.cleanup()

    def test_post_write_logs_vault_write(self):
        h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/vault/10-Projects/x/a.md"}}, self._env)
        files = os.listdir(self._tmp.name)
        self.assertEqual(len(files), 1)
        self.assertIn("a.md", open(os.path.join(self._tmp.name, files[0]), encoding="utf-8").read())

    def test_post_write_inbox_hint(self):
        r = h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/vault/00-Inbox/unprocessed/x.md"}}, self._env)
        self.assertIn("lifecycle", r.stderr)

    def test_post_write_non_vault_noop(self):
        h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/other/x.md"}}, self._env)
        self.assertEqual(os.listdir(self._tmp.name), [])

    def test_stop_report_prints_writes(self):
        h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/vault/10-Projects/x/a.md"}}, self._env)
        r = h.run_hook("stop-report.py", {}, self._env)
        self.assertIn("1 个 vault 笔记", r.stderr)

    def test_stop_report_empty(self):
        r = h.run_hook("stop-report.py", {}, self._env)
        self.assertEqual(r.stderr, "")

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.hook.test_post_stop -v`
Expected: FAIL（ModuleNotFoundError）。

- [ ] **Step 3: 实现**

`hooks/post-write-processor.py`:
```python
#!/usr/bin/env python3
"""PostToolUse:Write → 记录写入 + 落 00-Inbox/unprocessed 时提示调 lifecycle。"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import config, state

INBOX_UNPROCESSED = "/00-Inbox/unprocessed/"

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or ""
    if not file_path or not config.is_vault_path(file_path):
        sys.stdout.write(raw); return 0
    state.log_write(file_path)
    normalized = file_path.replace("\\", "/")
    if INBOX_UNPROCESSED in normalized:
        sys.stderr.write("[obsidian-suite] 新笔记落在 00-Inbox/unprocessed/：可调 Skill(obsidian-suite:lifecycle) 做 PARA 分类。\n")
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
```

`hooks/stop-report.py`:
```python
#!/usr/bin/env python3
"""Stop → 输出本会话 vault 写入报告。"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import state

def main():
    try:
        writes = state.load_state().get("writes", [])
    except Exception:
        writes = []
    if writes:
        paths = "\n  ".join(w["path"] for w in writes[-10:])
        sys.stderr.write(f"[obsidian-suite] 本会话写入 {len(writes)} 个 vault 笔记：\n  {paths}\n")
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.hook.test_post_stop -v`
Expected: 5 个测试全 PASS。

- [ ] **Step 5: 全量回归**

Run: `python -m unittest discover -s tests -t .`
Expected: 无失败。

- [ ] **Step 6: Commit**

```bash
git add hooks/post-write-processor.py hooks/stop-report.py tests/hook/test_post_stop.py
git commit -m "feat(obsidian-suite): post-write processor + stop report hooks"
```

---

### Task 8: `hooks/hooks.json` 全量注册

**Files:**
- Modify: `hooks/hooks.json`
- Test: `tests/hook/test_hooks_json.py`

**Interfaces:**
- Consumes: 5 个 hook 脚本均已存在（Task 5/6/7）。
- Produces: 完整 hooks.json（PreToolUse×2 / UserPromptSubmit / PostToolUse / Stop）。

- [ ] **Step 1: 写失败测试**

`tests/hook/test_hooks_json.py`:
```python
import json, os, unittest

class HooksJsonTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "hooks.json")
        self.cfg = json.load(open(self.path, encoding="utf-8"))

    def test_expected_hook_ids_present(self):
        ids = []
        for event, entries in self.cfg["hooks"].items():
            for e in entries:
                ids.append(e.get("id", ""))
        for expected in ("obsidian-suite:pre-write-guard", "obsidian-suite:pre-skill-marker",
                         "obsidian-suite:prompt-intent", "obsidian-suite:post-write-processor",
                         "obsidian-suite:stop-report"):
            self.assertIn(expected, ids)

    def test_commands_point_to_existing_scripts(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..")
        for event, entries in self.cfg["hooks"].items():
            for e in entries:
                for h in e.get("hooks", []):
                    cmd = h.get("command", "")
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/", cmd)
                    script = cmd.split("${CLAUDE_PLUGIN_ROOT}/")[1].split('"')[0]
                    self.assertTrue(os.path.exists(os.path.join(root, script)), script)

    def test_matchers(self):
        pretool = {e.get("id"): e.get("matcher", "") for e in self.cfg["hooks"]["PreToolUse"]}
        self.assertEqual(pretool["obsidian-suite:pre-write-guard"], "Write|Edit|MultiEdit")
        self.assertEqual(pretool["obsidian-suite:pre-skill-marker"], "Skill")

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m unittest tests.hook.test_hooks_json -v`
Expected: FAIL（当前 hooks.json 只有 pre-write-guard 一条，缺 4 个 id）。

- [ ] **Step 3: 实现**

`hooks/hooks.json`（整体替换）:
```json
{
  "$schema": "https://json.schemastore.org/claude-code-settings.json",
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [
          { "type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/pre-write-guard.py\"", "timeout": 10 }
        ],
        "description": "obsidian-suite hub hook: vault Write/Edit/MultiEdit 需先调 obsidian-suite:writing（skill marker 门禁）。绕过：OBSIDIAN_BYPASS_SKILL=1。",
        "id": "obsidian-suite:pre-write-guard"
      },
      {
        "matcher": "Skill",
        "hooks": [
          { "type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/pre-skill-marker.py\"", "timeout": 10 }
        ],
        "description": "obsidian-suite:writing 被调时自动落 skill marker（TTL 5min）。",
        "id": "obsidian-suite:pre-skill-marker"
      }
    ],
    "UserPromptSubmit": [
      {
        "matcher": "",
        "hooks": [
          { "type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/prompt-intent.py\"", "timeout": 10 }
        ],
        "description": "命中写作意图关键词时注入 obsidian-suite:writing 引导。",
        "id": "obsidian-suite:prompt-intent"
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Write",
        "hooks": [
          { "type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/post-write-processor.py\"", "timeout": 10 }
        ],
        "description": "vault 写入后记录 + Inbox 分类提示。",
        "id": "obsidian-suite:post-write-processor"
      }
    ],
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          { "type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/stop-report.py\"", "timeout": 10 }
        ],
        "description": "会话结束输出 vault 写入报告。",
        "id": "obsidian-suite:stop-report"
      }
    ]
  }
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m unittest tests.hook.test_hooks_json -v`
Expected: 3 个测试全 PASS。

- [ ] **Step 5: 全量回归**

Run: `python -m unittest discover -s tests -t .`
Expected: 无失败。

- [ ] **Step 6: Commit**

```bash
git add hooks/hooks.json tests/hook/test_hooks_json.py
git commit -m "feat(obsidian-suite): register all 5 hooks in hooks.json"
```

---

### Task 9: Skill / README 反哺

**Files:**
- Modify: `skills/writing/SKILL.md`
- Modify: `skills/lifecycle/SKILL.md`
- Modify: `skills/link/SKILL.md`
- Modify: `README.md`

**Interfaces:**
- Consumes: Task 1 spike 决策（M1 或 M2）。
- Produces: 文档与实现一致。

- [ ] **Step 1: writing SKILL.md 加触发前置**

在 `skills/writing/SKILL.md` 的 `## 职责` 之前插入：
```markdown
## 触发前置（v0.2）
- 本 skill 被调用时，`pre-skill-marker` hook 自动落 marker（TTL 默认 5 分钟）。
- 之后对 vault 的 Write/Edit/MultiEdit 才会被 `pre-write-guard` 放行。
- **不调本 skill 直接写 vault → 会被 deny。** 绕过：`OBSIDIAN_BYPASS_SKILL=1`。
- vault 路径：`OBSIDIAN_VAULT_PATH` env（逗号分隔多 vault），未设置则从 cwd 向上找 `.obsidian/`。
```

- [ ] **Step 2: lifecycle / link SKILL.md 更新触发域**

`skills/lifecycle/SKILL.md`：Trigger 改为"PostToolUse:Write hook 已实现（仅记录写入 + Inbox 提示）；完整 classify/consolidate/report 由 agent 调本 skill"。

`skills/link/SKILL.md`：Trigger 改为"PostToolUse:Write hook 已实现（仅记录）；backlink 建议由 agent 调本 skill"。

- [ ] **Step 3: README 配置表**

在 README 的 Hub Hook 段后追加：
````markdown
## 配置（v0.2）

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `OBSIDIAN_VAULT_PATH` | 自动发现 | vault 根路径，逗号分隔多 vault；不设则从 cwd 向上找 `.obsidian/` |
| `OBSIDIAN_SKILL_MARKER_TTL` | `300` | skill marker 有效秒数 |
| `OBSIDIAN_SUITE_STATE_DIR` | `~/.config/obsidian-suite` | 状态目录（marker + 写日志） |
| `OBSIDIAN_BYPASS_SKILL` | 未设 | `1` = 跳过技能门禁（仅用户显式"绕过 hook"时） |

示例（settings.json）：
```json
{ "env": { "OBSIDIAN_VAULT_PATH": "D:\\ObsidianWorkSpace\\workspace" } }
```

## Hooks（v0.2）

| Hook | 事件 | 作用 |
|---|---|---|
| `pre-write-guard` | PreToolUse:Write\|Edit\|MultiEdit | skill-marker 门禁 + 内容保鲜校验 |
| `pre-skill-marker` | PreToolUse:Skill | writing skill 被调时落 marker |
| `prompt-intent` | UserPromptSubmit | "记一下/写个/保存"关键词注入引导 |
| `post-write-processor` | PostToolUse:Write | 记录写入 + Inbox 分类提示 |
| `stop-report` | Stop | 会话写入报告 |
```
````

- [ ] **Step 4: 验证文档与实现一致**

Run: `grep -n "OBSIDIAN_VAULT_PATH" README.md skills/writing/SKILL.md`
Expected: 两处都出现；`hooks/lib/config.py` 用同名 env。

- [ ] **Step 5: Commit**

```bash
git add skills/writing/SKILL.md skills/lifecycle/SKILL.md skills/link/SKILL.md README.md
git commit -m "docs(obsidian-suite): backfill skills + README for v0.2"
```

---

### Task 10: 全量验证 + 端到端

**Files:**
- 无新文件（验证任务）。

**Interfaces:**
- Consumes: 全部实现。

- [ ] **Step 1: 全量单测**

Run: `cd "C:/Users/11245/.claude/plugins/obsidian-suite" && python -m unittest discover -s tests -t . -v`
Expected: 全部 PASS（config 7 + state 5 + guard 12 + guard_hook 7 + marker_hook 4 + post_stop 5 + hooks_json 3 ≈ 43 用例）。

- [ ] **Step 2: 现有 vault 无回归**

用真 vault 路径跑一次 guard：
```bash
cd "C:/Users/11245/.claude/plugins/obsidian-suite"
OBSIDIAN_VAULT_PATH="D:/ObsidianWorkSpace/workspace" OBSIDIAN_SUITE_STATE_DIR=$(mktemp -d) \
  python -c "
import json, subprocess, sys
payload={'tool_name':'Write','tool_input':{'file_path':r'D:\ObsidianWorkSpace\workspace\10-Projects\x\new.md','content':'---\nokm: dated\nkind: knowledge\nvalid_until: 2026-12-01\n---\nbody'}}
r=subprocess.run([sys.executable,'hooks/pre-write-guard.py'],input=json.dumps(payload),capture_output=True,text=True)
d=json.loads(r.stdout)
assert d['hookSpecificOutput']['permissionDecision']=='deny', '无 marker 应 deny'
print('无 marker deny OK')
subprocess.run([sys.executable,'hooks/pre-skill-marker.py'],input=json.dumps({'tool_name':'Skill','tool_input':{'skill':'obsidian-suite:writing'}}),capture_output=True,text=True)
r2=subprocess.run([sys.executable,'hooks/pre-write-guard.py'],input=json.dumps(payload),capture_output=True,text=True)
d2=json.loads(r2.stdout)
assert d2['hookSpecificOutput']['permissionDecision']=='allow', '有 marker 应 allow'
print('有 marker allow OK')
"
```
Expected: 两行 OK。

- [ ] **Step 3: 清理探针残留**

Run: `ls tests/fixtures/`
Expected: 空或仅 spike-result.txt；`hooks/probe-skill.py` 不存在。

- [ ] **Step 4: 汇总**

在 task report 写：用例数、真 vault 冒烟结果、M1/M2 决策、待用户拍板项（commit 授权、是否发布 marketplace）。

---

## Self-Review

- **Spec 覆盖**：D1→Task2、D3/D6/D7/D8→Task3/5、内容校验→Task4、M1/D5→Task1/5、H3→Task5、H4/H5→Task7、hooks.json→Task8、L3→Task9、测试§6→各 Task。全部有 Task 对应。
- **占位符**：无 TBD/TODO；M2 是明确的分支路径（Task 1 决策驱动），非占位。
- **类型一致**：`resolve_vaults/is_vault_path/vault_root_of`、`drop_skill_marker/has_valid_skill_marker/log_write`、`check_freshness` 在 Task 2/3/4 定义，Task 5/6/7 引用一致。
