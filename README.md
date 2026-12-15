<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <img src="assets/logo.svg" alt="respire — local encrypted memory for ZCode">
</picture>

# respire-zcode

English | [简体中文](README.zh-CN.md)

Respire connects ZCode to an already-running Respire Runtime through its `/v1/*` HTTP API. It automatically injects memory titles, hands explicit storage requests back to the model for review, checks storage once at Stop, and guards recognized write attempts. This migration tracks [respire#220](https://github.com/risense-ai/respire/issues/220).

The plugin vendors the dependency-free Python client at [hooks/respire_runtime.py](hooks/respire_runtime.py). Windows hooks use native PowerShell 5.1 `Invoke-RestMethod` with Bearer authentication, so Python is optional on Windows. Other platforms use `python3` or `python`. Hooks never spawn an engine CLI, install an engine, start Runtime, or fall back to legacy RPC. Account, sync and model management belong to the host application.

## Install

```sh
git clone https://github.com/risense-ai/respire-zcode.git
cd respire-zcode
python3 -B scripts/validate_plugin.py
```

In ZCode, choose **Plugin Marketplace → Add → Add marketplace**, select the repository root, then install **risense-zcode → respire**. Start a new session to activate its hooks. The marketplace manifest is `.claude-plugin/marketplace.json`; the plugin manifest is `.zcode-plugin/plugin.json`. Manage or disable it through **Settings → Plugins**.

## Runtime discovery and authentication

| Setting | Behavior |
| --- | --- |
| Main data root | `RSRS_DATA_DIR`, otherwise `~/.rsrs` |
| Discovery | Verify `<root>/runtime/endpoint.json` with `GET /v1/health`; then use `RSRS_RPC_PORT`, otherwise `15169` |
| Endpoint failures | Only connection failures or timeouts advance discovery; malformed metadata, identity mismatch, denied access and invalid health fail explicitly |
| Local Bearer | `RSRS_RPC_TOKEN`, otherwise `<root>/runtime/token` |
| Legacy files | Root `runtime.json` and `agent.json` are never read |
| Explicit Python client target | `url` or `port` selects a remote profile, including loopback tunnels; supply an explicit token, since local credentials are not inherited |

Never display the token or put it in prompts, logs or memory. An unavailable Runtime produces visible guidance or `Memory: unavailable`; it is not reported as an empty library. The extended health response supplies `session.has_token`, `session.user` and `local_total` for login and first-day guidance. Missing optional fields remain unknown.

## Hook behavior

| Event | Behavior |
| --- | --- |
| SessionStart | Injects the Runtime playbook and reads verified health once for login/library guidance |
| UserPromptSubmit | `POST /v1/memories/recall` with `query` and `top_k`; injects only hit score, short ID and title |
| Explicit storage prefixes | `记：`, `存：`, `记录：`, `记住：`, `remember:` and `store:` return pending with no write; the text is a fact to review, not work to execute |
| `/nomem` or `#nomem` | Skips automatic recall for this turn and still re-arms the request's Stop latch |
| PreToolUse | Guards Bash, Shell, PowerShell and all six known MCP memory write tools |
| Stop | One bounded storage review per real request, guarded by a session-local exclusive latch; probes health only and silently allows stopping when Runtime is unavailable |

Before a write, the model reads `/v1/prompt` and `/v1/agent-config`, recalls same-topic candidates and reads their full bodies. It prefers update > merge > attach > new. New important records require a real parent whose body has been read; unresolved placement stays pending. Mode refusals never authorize changing modes or switching tools.

Reviewed mutations use RuntimeClient's pinned `expected_scope`, operation IDs and idempotency keys. The client rechecks identity before submission, blocks recognizable secrets and never retries writes. Read back all submitted fields after a write. Unknown outcomes require a single receipt lookup and read-only inspection, not resubmission. See [the playbook](skills/respire/SKILL.md) for API mappings and examples. The supplied contract has no restore endpoint; unsupported operations remain pending.

## Write guard boundary

The six MCP names are `memory_remember`, `memory_update`, `memory_attach`, `memory_extract`, `memory_forget` and `memory_restore`, including `mcp__<server>__` namespaces. They are denied because the hook cannot bind their target store to the verified Runtime.

Recognized Shell mutations under `/v1/memories` are also denied. The parser dequotes literal tokens, handles curl method/body short flags and PowerShell REST methods, and inspects both `command` and `cmd`, including nested values. GET requests, recall/candidates POSTs and unrelated tools pass. Recognized legacy CLI writes are refused as well. A denial keeps that attempt pending; do not switch tools to evade it.

The guard does not sandbox arbitrary programs, unknown aliases, dynamically constructed URLs or indirect scripts. Reviewed client operations still require the model's policy, candidate and placement review. General hook failures preserve the session; recognized writes fail closed with a `permissionDecision: deny` response. Every hook exits zero so the host can consume its JSON decision.

## Visibility and ZCode protocol

`Memory: N found` counts candidates actually injected after credential-title filtering, threshold, limit and text budget. It does not mean any memory was adopted. Empty valid hits produce `Memory: no match`; failed requests produce `Memory: unavailable`; skipped inputs produce `Memory: skipped`. Prefix requests show `Save: needs review` and never a fabricated save receipt.

`Used:` is emitted only after reading and actually using a body. Default to `[ref]`, use `[basis]` only with current checkable evidence and `[history]` for outdated or conflicting history. Include a real ID prefix and a short title derived from the record, at most 24 Unicode characters. Strict JSON or fixed-format requests omit all status labels. Scores and save receipts never establish truth.

ZCode consumes `{"additionalContext":"..."}` for context, `{"decision":"block","reason":"..."}` for Stop and `hookSpecificOutput.permissionDecision` for PreToolUse. Its command schema does not support `commandWindows`. `hooks.json` uses the `${CLAUDE_PLUGIN_ROOT}` placeholder and a PowerShell → Python interpreter chain; neither implementation falls back to a different memory transport.

## Optional configuration

Copy `hooks/respire.config.example.json` to `hooks/respire.config.json`, or set `RESPITE_CONFIG` to a JSON file. A new hook process reads changes. The old executable-path setting is no longer used.

| Field | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Master switch |
| `session_rules` | `true` | Session playbook |
| `recall_threshold` | `0.0` | Optional score floor; zero passes all valid scores |
| `recall_limit` | `5` | Maximum injected candidates |
| `min_prompt_chars` | `2` | Minimum query length |
| `budget_chars` | `1500` | Candidate title text budget |
| `store_nudge_every` | `1` | Stop reminder every N requests; zero disables it |
| `skip_prefixes` | `[]` | Host-internal prefixes that do not re-arm Stop |
| `log` | `true` | Sanitized hook diagnostics, rotated at 256 KB |

Hook state uses `RESPITE_DATA`, then `ZCODE_PLUGIN_DATA`, then the script directory. Runtime discovery uses the separate main data root. Each session keeps its own Stop latch and request markers; a new real prompt re-arms only that session.

## Validation and packaging

```sh
python3 -B scripts/validate_plugin.py
python3 -B -m unittest discover -s tests -p 'test_*.py' -v
python3 -B -m unittest discover -s .github/scripts -p 'test_*.py' -v
bash tests/test_hooks.sh
bash scripts/package.sh
```

On Windows use `py -B` in place of `python3 -B`. `test_wrappers.py` runs HTTP fixture contracts and syntax checks with Windows PowerShell 5.1, or `pwsh` on Unix. Tests use isolated temporary profiles and loopback HTTP fixtures; they do not read or write the user's library. Native host sessions and a live Runtime require separate acceptance testing.

Both packaging paths include the vendored client and native Windows hook; `release.py` verifies they exist in the ZIP. `package.sh` creates a local ZIP; the release workflow archives only committed files and verifies source identity. See [artifact cleanup](docs/artifact-cleanup.md) for the separate release retention policy.

License: [MIT](LICENSE).
