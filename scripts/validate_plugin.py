#!/usr/bin/env python3
"""respire 插件自检 —— 结构与规范校验（对齐 ZCode 插件规范），零第三方依赖。

用法: python3 scripts/validate_plugin.py   （退出码 0=通过；任一 FAIL=1）
"""
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
failed = False


def ok(msg: str) -> None:
    print(f"OK: {msg}")


def fail(msg: str) -> None:
    global failed
    failed = True
    print(f"FAIL: {msg}", file=sys.stderr)


def read_text(rel: str) -> str:
    p = os.path.join(ROOT, rel)
    if not os.path.isfile(p):
        fail(f"missing {rel}")
        return ""
    with open(p, encoding="utf-8") as f:
        text = f.read()
    if not text.strip():
        fail(f"empty {rel}")
    else:
        ok(rel)
    return text


def parse_json(rel: str):
    text = read_text(rel)
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception as e:
        fail(f"invalid JSON {rel}: {e}")
        return None


REQUIRED = [
    ".zcode-plugin/plugin.json",
    "hooks/hooks.json",
    "hooks/respire.py",
    "hooks/respire_runtime.py",
    "hooks/respire.config.example.json",
    ".claude-plugin/marketplace.json",
    "skills/respire/SKILL.md",
    "tests/test_hooks.sh",
    "tests/test_wrappers.py",
    "scripts/package.sh",
    "scripts/release.py",
    "scripts/respire.ps1",
    "README.md",
    "README.zh-CN.md",
    "CHANGELOG.md",
    "LICENSE",
]
for rel in REQUIRED:
    read_text(rel)

# manifest 规范（ZCode：.zcode-plugin/plugin.json）
manifest = parse_json(".zcode-plugin/plugin.json")
if manifest:
    if manifest.get("name") != "respire":
        fail("manifest name must be respire")
    else:
        ok("manifest name")
    ver = str(manifest.get("version") or "")
    if not re.match(r"^\d+\.\d+\.\d+$", ver):
        fail(f"manifest version must be plain SemVer: {ver!r}")
    else:
        ok(f"manifest version {ver}")
    if manifest.get("hooks") != "./hooks/hooks.json":
        fail('manifest hooks must be "./hooks/hooks.json"')
    else:
        ok("manifest hooks pointer")
    skills = str(manifest.get("skills") or "")
    if not skills.startswith("./"):
        fail("manifest skills must be a ./ relative path")
    elif not os.path.isdir(os.path.join(ROOT, skills)):
        fail(f"manifest skills dir missing: {skills}")
    else:
        ok("manifest skills pointer")

# hooks 规范：事件合法（ZCode 仅七事件，本插件用三）、command 走 ${CLAUDE_PLUGIN_ROOT}、
# Windows 先走 PowerShell 包装（scripts/respire.ps1 判断真解释器）再回落 python3||python 链；
# ZCode 不认 commandWindows 字段（schema 未收录，禁带）
hooks_cfg = parse_json("hooks/hooks.json")
if hooks_cfg:
    events = hooks_cfg.get("hooks") or {}
    if set(events) - {"SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"}:
        fail(f"unexpected events: {sorted(set(events) - {'SessionStart', 'UserPromptSubmit', 'PreToolUse', 'Stop'})}")
    else:
        ok("hook events subset")
    guards = events.get("PreToolUse") or []
    matcher = guards[0].get("matcher", "") if guards else ""
    for tool in ("Bash", "Shell", "PowerShell") + tuple(
            prefix + "memory_" + verb for prefix in ("", "mcp__respire__")
            for verb in ("remember", "update", "attach", "extract", "forget", "restore")):
        if not re.fullmatch(matcher, tool):
            fail(f"PreToolUse must guard {tool}")
    if re.fullmatch(matcher, "memory_recall"):
        fail("PreToolUse must leave unrelated read tools alone")
    for ev, groups in events.items():
        if not isinstance(groups, list) or not groups:
            fail(f"hooks.{ev} must be a non-empty array")
            continue
        for g in groups:
            if ev == "SessionStart":
                m = str(g.get("matcher") or "")
                for want in ("startup", "resume", "clear", "compact"):
                    if want not in m.split("|"):
                        fail(f"SessionStart matcher must cover {want}: {m!r}")
                else:
                    ok("SessionStart matcher")
            for h in (g.get("hooks") or []):
                if h.get("type") != "command":
                    fail(f"{ev}: handler type must be command")
                extra = set(h) - {"type", "command", "enabled", "async", "shell", "timeout", "timeoutMs", "statusMessage"}
                if extra:
                    fail(f"{ev}: unsupported fields for ZCode command hook: {sorted(extra)}")
                cmd = h.get("command") or ""
                if "${CLAUDE_PLUGIN_ROOT}" not in cmd:
                    fail(f"{ev}: command must use ${{CLAUDE_PLUGIN_ROOT}}")
                if "python3 " not in cmd or " || python " not in cmd:
                    fail(f"{ev}: command should carry python3||python fallback chain")
                if "scripts/respire.ps1" not in cmd:
                    fail(f"{ev}: command should lead with the Windows PowerShell wrapper (scripts/respire.ps1)")
                if "commandWindows" in h:
                    fail(f"{ev}: commandWindows is not a ZCode field; drop it")
                t = h.get("timeout")
                if not isinstance(t, (int, float)) or t <= 0:
                    fail(f"{ev}: timeout must be positive (seconds)")
                if not h.get("statusMessage"):
                    fail(f"{ev}: statusMessage missing")
    ok("hooks.json shape")

# 主脚本可编译 + exit 0 + ZCode 输出契约（上下文、Stop block、PreToolUse deny）。
for script in ("hooks/respire.py", "hooks/respire_runtime.py"):
    try:
        compile(read_text(script), script, "exec")
        ok(f"{script} compiles")
    except Exception as e:
        fail(f"{script} compile: {e}")
src = read_text("hooks/respire.py")
if src:
    if "sys.exit(0)" not in src:
        fail("respire.py must keep exit 0 so the fallback chain preserves hook decisions")
    else:
        ok("exit 0 preserves hook decisions")
    if '"additionalContext"' not in src:
        fail('respire.py must emit {"additionalContext": ...} — ZCode ignores plain-text stdout')
    else:
        ok("additionalContext output contract")
    if '"decision": "block"' not in src:
        fail('respire.py Stop must emit {"decision": "block", "reason": ...}')
    else:
        ok("stop block contract")
    if re.search(r'"decision"\s*:\s*"deny"', src):
        fail('respire.py must not emit decision "deny" — ZCode enum is approve|block')
    else:
        ok("no invalid top-level deny decision")
    if not re.search(r'"permissionDecision"\s*:\s*"deny"', src):
        fail("respire.py must emit the PreToolUse permissionDecision deny contract")
    else:
        ok("PreToolUse deny contract")

# Check transport and guard behavior without discovering any real Runtime.
if src:
    import importlib.util
    sys.path.insert(0, os.path.join(ROOT, "hooks"))
    try:
        spec = importlib.util.spec_from_file_location("respire_validation", os.path.join(ROOT, "hooks/respire.py"))
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        for verb in ("remember", "update", "attach", "extract", "forget", "restore"):
            result = hook.on_pre_tool_use({"tool_name": "mcp__respire__memory_" + verb}, {"log": False}, None)
            if result.get("hookSpecificOutput", {}).get("permissionDecision") != "deny":
                fail(f"unguarded MCP memory_{verb}")
        for command in ('curl "-X" "POST" http://localhost/v1/memories',
                        'curl -sSXPOST http://localhost/v1/memories',
                        'curl -sSX POST http://localhost/v1/memories',
                        'curl -d{} http://localhost/v1/memories',
                        'irm -Method Delete http://localhost/v1/memories/id'):
            result = hook.on_pre_tool_use({"tool_name":"Shell", "tool_input":{"command":"echo safe", "cmd":command}}, {"log": False}, None)
            if result.get("hookSpecificOutput", {}).get("permissionDecision") != "deny":
                fail("unguarded Shell direct write")
        if hook._shell_memory_write('curl -XPOST --json={} http://localhost/v1/memories/recall'):
            fail("read-only recall POST must pass the guard")
        ok("six write tools and Shell direct-write guards")
    except Exception as error:
        fail(f"hook guard validation: {type(error).__name__}")
    finally:
        sys.path.pop(0)
    if re.search(r"import subprocess|/api/rpc|cli\.exec|run_rsrs|find_rsrs", src):
        fail("legacy transport in Python hook")
ps_src = read_text("scripts/respire.ps1")
for required in ("Invoke-RestMethod", "/v1/health", "runtime/endpoint.json", "runtime/token", "15169",
                 "session.has_token", "session.user", "local_total", "remember|update|attach|extract|forget|restore"):
    if required not in ps_src:
        fail(f"PowerShell Runtime contract missing: {required}")
if re.search(r"Invoke-Rsrs|Find-Rsrs|ProcessStartInfo|/api/rpc|cli\.exec", ps_src):
    fail("legacy transport in PowerShell hook")

# marketplace 清单（本地测试市场：仓根即市场根）
mp = parse_json(".claude-plugin/marketplace.json")
if mp:
    if mp.get("name") != "risense-zcode":
        fail("marketplace name must be risense-zcode")
    plugs = mp.get("plugins") or []
    entry = next((p for p in plugs if p.get("name") == "respire"), None)
    if not entry:
        fail("marketplace must list plugin respire")
    else:
        if str(entry.get("source") or "") != "./":
            fail('marketplace entry source must be "./"')
        else:
            ok("marketplace lists respire (source ./)")
        if manifest and str(entry.get("version") or "") != str(manifest.get("version")):
            fail("marketplace entry version must match manifest version")
        else:
            ok("marketplace version sync")

# 敏感模式扫描（分发前自检）
SECRET = re.compile(r"sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY")
for dirpath, dirnames, filenames in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", "node_modules", "dist"}]
    for fn in filenames:
        if fn.endswith((".pyc", ".webp", ".png", ".jpg")):
            continue
        p = os.path.join(dirpath, fn)
        try:
            with open(p, encoding="utf-8", errors="ignore") as f:
                if SECRET.search(f.read()):
                    fail(f"secret-like pattern in {os.path.relpath(p, ROOT)}")
        except Exception:
            pass
ok("secret scan done")

print("----")
if failed:
    print("VALIDATE: FAIL")
    sys.exit(1)
print("VALIDATE: PASS")
sys.exit(0)
