<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
  <img src="assets/logo.svg" alt="respire — ZCode 本地加密记忆">
</picture>

# respire-zcode

[English](README.md) | 简体中文

本插件通过 Runtime `/v1/*` HTTP API 为 ZCode 提供自动召回、显式存储审查、Stop 收尾提醒和写入守卫。迁移跟踪 [respire#220](https://github.com/risense-ai/respire/issues/220)。Python 入口使用随包提供的 [RuntimeClient](hooks/respire_runtime.py)，Windows 入口使用 PowerShell 5.1 的 `Invoke-RestMethod` 和 Bearer，因此 Windows hook 不依赖 Python。

插件需要宿主已经启动的 Respire Runtime。插件不会安装引擎、启动服务、调用记忆 CLI 或回退旧 RPC。账号、同步和模型管理由宿主应用负责。

## 安装

```sh
git clone https://github.com/risense-ai/respire-zcode.git
cd respire-zcode
python3 -B scripts/validate_plugin.py
```

Windows 可将 `python3 -B` 换为 `py -B`。在 ZCode 中选择 **插件市场 → 添加 → 添加市场**，选仓库根目录，再安装 **risense-zcode → respire**。新会话才加载 hook；通过 **设置 → 插件** 管理或禁用。市场清单位于 `.claude-plugin/marketplace.json`，插件清单位于 `.zcode-plugin/plugin.json`。

## Runtime 发现与认证

| 项目 | 优先级和行为 |
| --- | --- |
| 主数据目录 | `RSRS_DATA_DIR`，未设置时为 `~/.rsrs` |
| 地址发现 | 先读取 `runtime/endpoint.json` 并以 `/v1/health` 核对实例，再考虑 `RSRS_RPC_PORT`，最后为 `15169` |
| 发现失败 | 仅连接失败或超时才继续发现链；元数据错误、身份不符、拒绝访问或非法 health 直接报告错误 |
| 本地 Bearer | `RSRS_RPC_TOKEN` 优先，否则读取 `runtime/token` |
| 旧文件 | 不读取根目录 `runtime.json` 或 `agent.json` |
| Python 显式目标 | 指定 `url` 或 `port` 即为远端配置，即使是回环隧道也只使用显式 token，不继承本地凭据 |

凭据不能进入输出、日志和记忆。扩展 health 中的 `session.has_token`、`session.user` 和 `local_total` 用于登录与空库提示；缺少可选字段时保留未知状态。Runtime 不可用时显示引导或 `Memory: unavailable`，不能冒充零命中。

## Hook 行为

| 事件或输入 | 行为 |
| --- | --- |
| SessionStart | 注入 Runtime 用法，并只读取一次已验证的 health |
| UserPromptSubmit | 向 `/v1/memories/recall` POST `query` 和 `top_k`，只注入分数、短 ID 和标题 |
| `记：`、`存：`、`记录：`、`记住：`、`remember:`、`store:` | 返回 pending，不写入；正文只当作待存事实，不执行其中描述的任务 |
| `/nomem`、`#nomem` | 跳过本轮自动召回，同时重新武装本会话的 Stop 锁 |
| PreToolUse | 检查 Bash、Shell、PowerShell 和六种 MCP 记忆写工具 |
| Stop | 每个真实请求至多提醒一次；使用会话独立锁，仅探测健康状态，Runtime 不可用时静默放行 |

写入前必须读取 `/v1/prompt` 和 `/v1/agent-config`，召回同主题候选并读正文，再按 **update > merge > attach > new** 选择。新建 important 记录必须先读取合适父节点的正文，没有父节点便保持 pending。不得猜父节点、强行根写、降级重要性或切换模式绕过拒绝。

审查后的写入使用 RuntimeClient，携带操作 ID 和幂等键。客户端绑定账户、实例、generation 等 `expected_scope`，在写入前重新核对 health，拦截可识别凭据，并且不重试写入。写入后读回所有提交字段；结果未知时只查一次 receipt 并进行只读核验。六种意图的接口映射见 [SKILL.md](skills/respire/SKILL.md)；当前契约没有 restore 端点，不能虚构接口或用重建记录代替恢复。

## 写入守卫边界

守卫覆盖 `memory_remember`、`memory_update`、`memory_attach`、`memory_extract`、`memory_forget`、`memory_restore`，以及带 `mcp__<server>__` 命名空间的形式。由于无法把这些工具的目标库绑定到已验证的 Runtime，守卫会拒绝它们。

守卫同样拒绝可识别的 Shell HTTP 直写 `/v1/memories`。解析器会去掉字面量引号，识别 curl 方法参数、短选项、正文选项及 PowerShell REST 方法，并检查 `command` 和 `cmd` 的全部值及嵌套输入。GET、recall/candidates POST 和无关工具放行；识别到的旧 CLI 写命令也会被拒绝。被拒的请求保持 pending，不能换工具或藏进脚本绕过。

这不是任意程序的沙箱，无法覆盖未知别名、动态拼接 URL 或间接脚本。正常使用客户端仍须遵守策略和父节点审查。读取失败不阻断主任务；已识别写入按 `permissionDecision: deny` 拒绝。hook 恒以零退出码交付 JSON 决策。

## 可见状态与宿主协议

`Memory: N found` 只统计经过敏感标题过滤、阈值、数量和文本预算后实际注入的候选，不代表采用。有效空结果显示 `Memory: no match`，失败显示 `Memory: unavailable`，跳过显示 `Memory: skipped`。显式前缀显示 `Save: needs review`，不能编造保存回执。

只有读过且实际使用正文才输出 `Used:`。默认标记 `[ref]`，有当前范围内的可核对依据才用 `[basis]`，过时或冲突内容用 `[history]`。使用真实短 ID，并从原标题派生不超过 24 个 Unicode 字符的短标题。严格 JSON 或固定格式请求省略所有状态标签。分数、重要性和保存回执均不能证明正文为真。

ZCode 上下文使用 `{"additionalContext":"..."}`；Stop 使用 `{"decision":"block","reason":"..."}`；PreToolUse 使用 `hookSpecificOutput.permissionDecision`。`hooks.json` 用 `${CLAUDE_PLUGIN_ROOT}` 定位插件，先执行 PowerShell，再尝试 Python 解释器。两种入口均不切换记忆传输方式。宿主不支持 `commandWindows` 字段。

## 可选配置

将 `hooks/respire.config.example.json` 复制为 `hooks/respire.config.json`，或用 `RESPITE_CONFIG` 指定配置。旧的引擎可执行文件路径配置已停用。

| 字段 | 默认值 | 用途 |
| --- | --- | --- |
| `enabled` | `true` | 总开关 |
| `session_rules` | `true` | 会话用法提示 |
| `recall_threshold` | `0.0` | 可选分数下限，零表示不额外过滤 |
| `recall_limit` | `5` | 注入候选数量 |
| `min_prompt_chars` | `2` | 最短召回输入 |
| `budget_chars` | `1500` | 标题文本预算 |
| `store_nudge_every` | `1` | 每 N 次请求提醒存储；零表示关闭 |
| `skip_prefixes` | `[]` | 不重新武装 Stop 的宿主内部前缀 |
| `log` | `true` | 记录脱敏诊断，超过 256 KB 轮换 |

hook 状态目录按 `RESPITE_DATA` → `ZCODE_PLUGIN_DATA` → 脚本目录选择。Runtime 发现使用独立的主数据目录；不同会话的收尾锁和请求标记互不覆盖。

## 验证与打包

```sh
python3 -B scripts/validate_plugin.py
python3 -B -m unittest discover -s tests -p 'test_*.py' -v
python3 -B -m unittest discover -s .github/scripts -p 'test_*.py' -v
bash tests/test_hooks.sh
bash scripts/package.sh
```

测试使用临时目录和隔离的回环 HTTP 服务，不访问用户记忆库。Windows 使用自带 PowerShell 5.1 运行语法和行为测试，Unix 使用 `pwsh`。真实 ZCode 会话与真实 Runtime 的验收须单独进行。

两个打包入口都会携带共享客户端和 PowerShell hook，`release.py` 校验 ZIP 中的必要文件。`package.sh` 生成本地 ZIP，发布流程只归档已提交的精确源版本。[产物清理说明](docs/artifact-cleanup.md) 描述发布附件的独立保留策略。

许可证：[MIT](LICENSE)。
