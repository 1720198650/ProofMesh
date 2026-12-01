# 黑板与验证契约

## 存储和事务

每道任务是一棵可递归细分的有向无环树。每个子节点有唯一父节点，节点标识在整个黑板上唯一，并可直接作为 Lean 局部假设名。SQLite 开启 WAL 和外键。认领与提交使用 `BEGIN IMMEDIATE` 串行化写入。耗时编译在事务外执行，写回时重新检查原租约及其轮次。

| 表 | 持久化内容 |
| --- | --- |
| `tasks` | 任务 ID、正式模块名、冻结的闭合命题、导入、验证后端、任务状态、合并正文及错误 |
| `nodes` | 父子边、闭合命题与导入、版本、状态、租约持有者和到期时间、认领轮次、模型与 harness、已验证证明项或胶水、最近草稿、贡献者和熔断证据 |
| `negative_cache` | 节点与版本、失败类别、策略指纹、尝试、诊断、建议、模型，以及服务器记录的编译证据 |
| `verifications` | 节点、认领轮次、层级和后端、检查结果、guard 结果、耗时、可用时的峰值 RSS、短诊断和可核验事实 |

`OPEN → LEASED` 后，证明通过进入 `VERIFIED`，拆分通过进入 `DECOMPOSED`。保存并释放、报告失败、租约过期均可返回 `OPEN`。同一版本有两个不同具名模型族报告 `STATEMENT_FALSE` 时进入 `NEEDS_REPLAN`。`PRUNED` 为规划器保留。任务由 `ACTIVE` 进入 `MERGED` 或 `MERGE_FAILED`。容器预检另记 `PREFLIGHT_PASSED` 或 `PREFLIGHT_FAILED`。

默认租期 1500 秒，可用 `--lease-ttl` 或 `PROOFMESH_LEASE_TTL` 设置。HTTP 守护线程每 `min(30, max(1, ttl // 3))` 秒回收一次，列出开放节点和认领时也回收。在途编译每隔三分之一租期为原认领轮次续租，编译结束即停止。重启后按数据库中的绝对到期时间处理。验证结果只能写回最初的认领轮次，即使同名成员再次认领，也会拒绝上一轮的迟到结果。

## 七个 MCP 工具

| 工具 | 输入与返回值 |
| --- | --- |
| `list_open_nodes` | 输入 `task_id`。返回可认领节点列表，含标识、父节点、命题及状态。 |
| `claim_node` | 输入 `node_id, agent_id`，可选 `model_family, harness`。返回冻结的完整模板、签名、到期时间、验证后端、Top-4 失败记录和最近 checkpoint。 |
| `verify_draft` | 输入 `node_id, agent_id, proof_body`。以允许 `sorry` 的 L1 检查草稿，续租并返回结构化结果。 |
| `submit_proof` | 同上。严格检查完整证明项，成功后提交为 `VERIFIED`。最后一个叶子触发合并。 |
| `submit_refinement` | 输入 `node_id, agent_id, child_specs, glue_proof`。每个 child spec 含 `node_id, statement` 和可选导入 `imports`。用 2–4 个子命题作为临时假设检查胶水，成功后原子写入父节点与子节点。 |
| `save_checkpoint` | 输入 `node_id, agent_id, partial_code`，可选 `note, release`。保存最新草稿，默认续租，指定 `release=true` 立即交接。 |
| `report_failure` | 输入 `node_id, agent_id, failure_class, tried_approach`，可选 `strategy_fingerprint, lean_error_digest, verifiable_fact, recommended_action, model_family`。压缩记录，立即释放租约，并返回状态。 |

`proof_body` 和 `glue_proof` 接受 `by ...` 等 Lean 证明项。服务构造定理声明。`statement` 是单行闭合命题，需要参数时应写显式量词。子目标继承父节点导入。MCP 结果在 `result.content[0].text` 中，成功返回 JSON 文本，工具拒绝时 `isError=true`。验证结果的 `ok, guard_ok, errors, lean_error_digest, verifiable_fact, duration_ms, peak_rss_mb, backend, compiler_checked` 区分静态、编译和运行环境结果。

失败类别为 `STATEMENT_FALSE`、`HYPOTHESIS_WEAK`、`MISSING_MATHLIB_LEMMA`、`TACTIC_TIMEOUT`、`OOM_BLOWUP`、`LOCAL_STUCK`。每节点每版本最多保留 32 条，按最近记录取四个不同的“失败类别、策略指纹”组合。诊断最多 300 字符。`[COMPILER-VERIFIED]` 来自服务器记录的本轮最近一次实际编译失败，`[AGENT-HYPOTHESIS]` 保存成员的解释和建议。编译失败本身无法证明数学命题为假。模型族由团队客户端申报，`unknown` 不参与熔断计数。

## 接口和权限

`POST /mcp` 支持 `initialize`、`notifications/initialized`、`ping`、`tools/list` 和 `tools/call`，使用无状态 JSON 响应。通知返回 HTTP 202 空正文。配置 `PROOFMESH_TOKEN` 或 `--token` 后，所有 API 和 MCP 数据请求都需要 Bearer 凭据。外部反向代理可用 `PROOFMESH_ORIGIN=https://团队域名` 声明允许的浏览器来源。单个团队令牌也可访问建题 REST 接口，此演示适用于受信任成员。

- `GET /api/health` 返回后端和健康状态。`GET /api/tasks` 返回任务摘要。
- `POST /api/tasks` 接受 `module_name, frozen_statement`，可选 `task_id, root_node_id, imports` 及成对出现的 `child_specs, glue_proof`。
- `GET /api/tasks/<id>` 返回节点、租约及失败记录。`GET /api/tasks/<id>/merged` 返回 `status, backend, merged_source, merge_error`。
- `python -m proofmesh.mcp_stdio --db demo.sqlite3 --verifier-backend mock` 直接使用本地黑板。`--url http://127.0.0.1:8765/mcp` 逐条代理到远端。两种方式使用相同的 JSON-RPC 输入和输出。

[Streamable HTTP 与 stdio 传输规范](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)

## 验证与合并

**L1 单节点。** 统一规范化局部 simp 属性，执行 `guard.check_lean_source`，检查冻结声明，再运行选定后端。mock 只模拟静态规则和显式失败 tactic，不提供 Lean 编译证据。lean 通过 `lake env lean -DmaxHeartbeats=400000 -DautoImplicit=false` 在指定的 `PROOFMESH_LEAN_PROJECT` 下编译，启用两个 Lake artifact cache 环境变量，限时 120 秒。真实任务须在隔离的私有 worker 中运行 L1。草稿可有占位，提交必须通过严格检查。

**合并。** 所有导入去重排序后放在绝对顶部。按依赖先后为叶子证明和中间胶水生成 `section / namespace ProofMesh.Node_<id> / theorem goal / end`。每个胶水证明通过有类型的局部 `have` 绑定已完成的子定理，根定理使用冻结的完整模块名。整文件再次过 guard。返回的 `MERGED` 表示拼装与静态检查完成。静态检查统计直接社区导入，平台的传递闭包仍由官方环境检查。

**L2 整文件。** 设置 `PROOFMESH_L2_IMAGE` 指向本机预装的固定镜像，镜像 WORKDIR 需包含项目和只读缓存，并提供 `lake`、`lean`、`timeout`。最后一个证明提交后自动执行 Docker 预检。管理员可调用 `service.run_preflight(task_id)` 重跑。仅挂载合并文件，禁网，根文件系统只读，128 PID、6 CPU、12 GiB RAM 和同额 memory-swap，单文件 256 MiB，容器内编译限时 900 秒。容器启动失败与编译失败都会记录并保留合并文件。未配置镜像时止于 `MERGED`。

**L3 官方核验。** 管理员在持有正式租约的隔离网关复核原题、依赖闭包、工具链和资源限制，通过原版 `tools/goldbach.py submit` 完成官方流程。ProofMesh 演示不连接平台提交接口。
