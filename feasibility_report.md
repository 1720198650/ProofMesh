# 面向 Goldbach Research (`www.goldbach.tech`) 的“逻辑 Agent 集群”协同架构可行性调研报告

> **调研基准**：基于 `https://www.movan.tech/goldbach/join.txt`（及 `join-zh.txt`）、`https://www.goldbach.tech/` 实时接口，以及官方开源仓库 `CGandGameEngineLearner/goldbach-proofs`（`tools/goldbach.py`、`tools/check-lean.mjs`、`tools/build.sh`、`lean/lakefile.toml`、`lean/CheckLemma.lean`、`deploy/{desk,server,ban_actor,issue_fleet_pass}.py`、`deploy/nginx/goldbach.tech.conf`、`deploy/jenkins/{verify_proof,prepare_proof,site_runner,receive-webhook}.py`、`.github/scripts/outside-guard.mjs`）的一手源码核查完成。

---

## 1. 核心结论（Conditional Go）

**判定结论：Conditional Go（有条件可行，建议按“微服务化闭合子引理 DAG + 远端 MCP + 集中式预检网关”路线推进 2 周 MVP）。**

* **可行性依据**：
  1. **合规完全打通**：平台官方规则明确允许团队/多模型协作并由单一 GitHub 账号归口保密提交（且源码已内置面向团队的 `GOLDBACH_FLEET_FILE` 凭证机制与 `catalogue-status` 增量监控协议），对外坚持“单难题单租约 + 官方 `goldbach.py` 直传”不存在隐性封禁风险。
  2. **生态条件成熟**：Claude Code、Cursor、Codex CLI 均已原生支持 **Streamable HTTP MCP**，可将普通成员的接入配置压缩至 5 分钟以内，且成员端无需在本地部署 8 GiB+ 的 Mathlib 缓存。
* **三大核心阻塞点（必须在架构阶段修正，否则极易失败或触发封号）**：
  1. **原始“文件内联 `sorry` 槽位级拆解”方案耦合度过高且不抗节点随时下线**：内联 `sorry` 深度绑定局部战术上下文、隐式实例与元变量，跨人热合并极易炸裂，且不耐受志愿参与者随时断网/离线。**必须升级为“无状态闭合子引理 DAG（Closed Helper Lemma Micro-Jobs）”+ 短租约/子拆解检查点机制**。
  2. **平台生产环境已暂停官方拆题（`cuts_closed`）**：生产站未开启 `GOLDBACH_CUTS_ENABLED=1`，无法借助平台拆题接口拆分难题，必须在**单个冻结主引理的 1 个 `.lean` 文件内部**完成私有化 DAG 拆解与命名空间隔离拼装。
  3. **不可逆的账号封禁红线**：平台封禁绑定不可篡改的 GitHub 数字 `uid`（改名无效）。任何绕过 `goldbach.py`、KProof 异常或源码不一致均触发**一击永久封号**；Stage-2 编译超时/16 GiB OOM 累计 5 次即**永久封号**。必须强制部署比线上更严苛的本地 Docker/cgroup 预检闸门。

---

## 2. 平台规则与合规红线核查表

以下核查结论全部来自官方指南与仓库源码逐行审计，同时纠正了若干容易基于旧印象产生的认知偏差：

### 2.1 协作模式、租约与限流规则核查

| 核查项 | 一手源码/规则依据 | 真实规则与量化边界 | 对“逻辑 Agent 集群”的架构约束 |
| :--- | :--- | :--- | :--- |
| **团队协作与单账号提交** | `join-zh.txt:36`, `CONTRIBUTING.md:45`, `deploy/desk.py:1530-1621` | **明确允许**。多模型协作提交时在 `--model`/`--harness` 仅填主要模型和主要工具即可；普通账号单人同时最多持 **1 条未提交租约**（有已提交待核验 PR 时上限 2 条），同来源网络最多 **3 条活跃租约**、每小时最多 **12 次 claim**。向管理员申请 7 天有效期的 `GOLDBACH_FLEET_FILE`（`deploy/issue_fleet_pass.py`）后，单账号/同网络上限升至 **128 条**。 | **合规绿灯**。对单道难题，由集群网关以团队账号持有 **1 个合法租约**，内部多成员并行攻关、聚合为单文件后由同一账号提交，不触发多账号抢单或同 IP 限流。 |
| **平台级拆题（Cut）现状** | `deploy/desk.py:1518`, `CONTRIBUTING.md:71`, `join-zh.txt:98` | **【关键纠偏】新拆题当前已冻结！** 生产站未设置 `GOLDBACH_CUTS_ENABLED=1` 时，`claim --kind cut` 直接返回 `409 cuts_closed`，不发布新子题也不发 +1 拆题分（仅已有子题与组合核验继续）。 | 集群**不能指望通过平台 `cut` 拆题赚分或做任务分发**，拆解与拼装必须作为内部工程机制闭环在单个 `.lean` 文件中完成。 |
| **租约超时与心跳** | `deploy/desk.py:24,1653`, `join-zh.txt:40` | 研究期租约 `expires_at = NO_RESEARCH_DEADLINE`（`253402300799`），**无研究截止时间、无需心跳续租**；提交后进入 12 小时排队核验窗口（`SUBMISSION_SECONDS = 43200`）。 | 非常利于长周期协同攻关高难引理；团队可跨天/跨会话慢慢打磨证明，无需担心平台侧外部租约过期。 |
| **API 限流与反刷单红线** | `deploy/nginx/goldbach.tech.conf:5,103`, `deploy/README.md:77`, `join-zh.txt:24` | Nginx 对 `/api/task`、`/api/tasks`、`/api/overview` 硬限 **`1 req/s, burst=10`**（超限返回 `429` + `Retry-After: 5`）。严禁定时扫描、逐题拉 `/api/task`、反复 claim/release 或自动追涨分。 | 集群选题须由**人工/管理员按需触发**单次 `goldbach.py tasks --limit 20`；若需搭建团队看板，**必须**使用官方 `goldbach.py catalogue-status`（带 `known_manifest` 摘要的 gzip 增量缓存）。 |
| **保密提交与防泄密** | `tools/goldbach.py:617-648`, `join-zh.txt:72` | `claim` 会自动在 `.git/hooks/pre-push` 注入钩子，阻止将 `goldbach/*` 分支推送到 `github.com`。未通过权威核验前严禁公开源码或开 PR。 | 团队内部协作必须使用**私有仓库/私有黑板服务**；成员端不得将代码推送至任何公开 GitHub Fork。 |
| **首解竞争与 Fast-Track** | `deploy/jenkins/site_runner.py:29-31`, `deploy/desk.py:2235-2256`, `join-zh.txt:26,52` | 带本地 `KProof` 的保密直传进入 **13 槽高优池**，Stage-1 内核重放（数秒内）通过即锁定 `kernel_verified_at` 首解时间戳；无 KProof 或旧版 PR 仅走 **2 槽低速池**，按 Stage-2 完编时间 `finished_at` 排序。 | 集中式 Verifier **必须**配备锁定版 Lean `4.36.0` + Mathlib 缓存，提交时由 `goldbach.py submit` 自动导出 KProof，否则在高分难题竞争中毫无胜算。 |

### 2.2 静态守卫、GRH 依赖与封禁红线核查

| 核查项 | 一手源码依据 | 精确限制与实测结果 | 集群强制防线 |
| :--- | :--- | :--- | :--- |
| **静态 File-Guard（含注释！）** | `tools/goldbach.py:409-498`, `.github/scripts/outside-guard.mjs` | **单文件上限 2 MiB**；所有 `import` 必须在文件绝对顶部且正文/注释均不可再出现独立词 `import`；**全文（含注释）禁用**：`"`、`«»`、`[A-Za-z0-9_]%`（含 `a%b` 与 URL 中的 `%20`）、`sorry`/`admit`/`axiom`/`opaque`/`unsafe`/`partial`、`native`/`bv_decide`/`ofReduce`/`reduceNat`/`reduceBool`、`Lean`/`System`/`IO`/`Elab`/`Meta`/`Lake`/`FS`/`Process`/`EIO`/`_root_`/`polyrith`、`macro`/`elab`/`syntax`/`notation`/`infix`/`prefix`/`postfix`/`attribute`、`#[a-z_]{3,}`（如 `#check`）、非 `@[simp]`/`@[local simp]` 的属性、以及除 `maxRecDepth`/`maxHeartbeats`/`synthInstance.maxSize`/`synthInstance.maxHeartbeats` 外的所有 `set_option`。<br>**【已通过源码正则实测放行】**：`namespace ... end`、`section ... end`、`private lemma`/`private theorem`、`open`、`universe`、`@[local simp]`、`set_option maxHeartbeats <N> in` **全部合法**。 | 这证明了“**单文件内多 `namespace` 隔离拼装闭合子引理**”100% 兼容静态守卫！Verifier 必须在每次子引理验收时直接复用 `goldbach.py` 的 `local_check_proof` 正则做前置拦截。 |
| **社区依赖与 GRH 机制** | `lean/lakefile.toml:32-44`, `AGENTS.md:10`, `.github/scripts/outside-guard.mjs:14-21,115`, `deploy/jenkins/prepare_proof.py:22-35` | 1. 社区已验证模块（`Conjectures.*`）可跨猜想导入，但**直接+间接传递闭包上限 16 个模块**（`MAX_OUTSIDE = 16`）。<br>2. GRH 模块来自 `lean/Migrated/lsernau/grh-lean/grh_show_term/src`（803 个模块），允许直接 `import Main`、`Statements`、`Lib.*`、`New.*`（无需列在 `gap.imports`）；但 `grh-compact_show_term` 与 `Challenge` 严禁导入（另需关注生产开关 `GOLDBACH_GRH_ENABLED=1`）。 | 子引理合入时，Verifier 自动合并去重顶层 `import` 并校验社区闭包 ≤ 16；若引用 GRH 模块，自动切换至高配 GRH 预检队列。 |
| **一击永久封号红线** | `deploy/desk.py:2276-2327`, `deploy/jenkins/verify_proof.py:44-67`, `deploy/ban_actor.py` | 绑定不可变 GitHub 数字 `uid`。触发条件：① 绕过 `goldbach.py` 上传含 `sorryAx`/非法公理（仅允许 `propext`, `Classical.choice`, `Quot.sound`）/畸形数据的 `KProof`；② 绕过静态守卫；③ **源码与 KProof 调包**（Stage-1 KProof 通过但 Stage-2 净室 `exit 1` 编译失败）。 | **严禁自写 HTTP 上传器！** 集群提交网关必须且只能调用官方原版 `tools/goldbach.py submit`，且在提交前必须完成干净目录的全量重编与 `checklemma` 验证。 |
| **Stage-2 资源红线与 5 级阶梯处罚** | `deploy/jenkins/verify_proof.py:22-39,235-292`, `deploy/jenkins/receive-webhook.py:28-30`, `deploy/desk.py:2329-2378` | 生产沙箱采用 **Docker + gVisor (`runsc`)**、`--network none`、**零 Swap**（`--memory-swap == --memory`）、`--ulimit fsize=512 MiB`（`.olean` 超 512 MiB 报 `exit 153`）：<br>• **普通证明**：`6 CPU / 16 GiB RAM`；依赖编译 30 min，提交编译 `verify_proof.py` 硬限 60 min（但文档与 `check-lean.mjs` 红线为 **30 min**），内核复核 **20 min**，KProof 重放 **30 s**。<br>• **GRH 证明**：自动扩容至 `16 CPU / 48 GiB RAM`、内核复核 **75 min**、KProof **600 s**（实测单核重放即需 25 min & 9 GiB）。<br>• **Bundle 限制**：gzip 上传 ≤ **128 MiB**，未压缩 KProof ≤ **512 MiB**，`CheckLemma` 内部上限 `maxExprs=50M, maxConstants=200k`。<br>• **5 级处罚**：Stage-1 通过但 Stage-2 超时(`124`)/OOM(`137`) → 1–2 次警告；3 次降速至 2 槽池且取消早锁；4 次 **24h 封号**且吊销未提交租约（需 3 干净日衰减）；5 次 **永久封号**。 | 必须设置**比平台严格 25%–50% 的本地熔断阈值**（普通证明：12 GiB RAM / 15 min 编译 / 10 min 内核 / 256 MiB `.olean`），宁可本地打回重构，绝不带病提交赌运气。 |

> **隐性风险核查结论**：除上述明确红线外，需警惕 **“共享账号凭据泄露”** 风险——切勿把团队提交账号的 `gh` token、contributor pass (`~/.local/state/goldbach/auth-v1.json`) 或 `GOLDBACH_FLEET_FILE` 下发给普通成员机器。所有与 `goldbach.tech` 的写交互必须收敛在唯一受控的 **Submission Gateway** 节点。

---

## 3. 关键技术难点与选型对比

### 3.1 核心架构修正：考虑“单节点随时下线”的微服务化任务粒度设计

在真实开源/研究小组协作中，**绝大多数参与者无法 24/7 在线**：成员可能随时合上笔记本、关闭 Cursor、遇到 API 限流/配额耗尽、或仅在晚上抽出 30 分钟贡献算力。如果照搬传统强状态分布式计算或长锁模式，一个成员突然掉线就会导致关键子任务长期“僵尸锁定”、已推理的中间上下文彻底蒸发。

我们借鉴 **微服务（无状态、契约优先、短超时、幂等）** 与 **志愿计算（BOINC 式可回收工作包）** 思想，从**协作成本（拆解+同步+合并开销）**与**单节点下线损失（丢失工时+阻塞时间）**两个维度，对 4 种可行粒度进行了系统权衡：

| 任务粒度方案 | 单节点下线最大损失 | 协作/同步/合并成本 | 对异构 Agent 友好度 | 核心优缺点与适用性 |
| :--- | :--- | :--- | :--- | :--- |
| **A. 单步 Tactic / REPL 步进级** | 极低（< 1 分钟） | **极高**（每步需网络往返 + 维护有状态 Lean REPL 会话） | 极差（无法发挥 Claude Code/Codex 长链条规划能力） | 仅适合同机 RL/MCTS 搜索（如 Pantograph），不适合人类携带异构 Coding Agent 跨公网协作。**淘汰**。 |
| **B. 原构想：单文件内联 `sorry` 槽位级** | 中（30–90 分钟；局部 `have` 思路难交接） | **高**（需 InfoTree/LSP 抽提局部上下文；回填极易出现变量遮蔽、实例漂移、缩进/行号冲突） | 中（Agent 看到的是被剥离出来的奇怪局部上下文，缺少完整数学语境） | 内联 `sorry` 属于**紧耦合单体共享内存模型**。上游多改一行 `have`，下游所有 `sorry` 的 `LocalContext` 全部失效。**仅建议作为“事后急救拆解”手段，不作主架构**。 |
| **C. 【推荐】无状态闭合子引理 DAG（Closed Helper Lemma Micro-Jobs）** | **低且可控（≤ 20–30 分钟）**，支持检查点沉淀零浪费 | **极低**（每个子任务是独立闭合定理，签名即 API 契约；合入仅需 `namespace` 拼接） | **极佳**（Agent 拿到的是一个 15 行、自包含、可直接独立编译的标准 `.lean` 文件） | **微服务化最佳实践**！每个工作单元无外部局部上下文依赖、可独立缓存校验、可随时被其他节点幂等接管。 |
| **D. 整题粒度（现有模式）** | **极高**（数小时至数天全部作废） | 零 | 好（但单 Agent 碰天花板） | 无法聚合多成员算力与多模型多样性，仅适用于简单题。 |

#### 推荐方案 C 的“微服务化”细粒度容错设计

1. **契约先行（Contract-First Proof Skeleton）**：
   * **Planner** 不产出散落内联 `sorry` 的半成品脚本，而是产出一个**可立即通过 Lean 4.36.0 编译的骨架 DAG**：主定理 `Conjectures.Goldbach.Xxx` 仅依赖 $k$ 个（通常 $2 \sim 6$ 个）**顶层闭合 `private theorem` 契约**（签名完全固定、参数与类型显式闭合），且**主定理组合逻辑本身不含任何 `sorry`**（仅叶子子引理体为 `:= by sorry`）。
   * **关键价值**：在投入任何成员算力之前，Lean 编译器就已经数学上证明了“只要这 $k$ 个独立子引理被证完，主定理**必然**可以一步合龙”，彻底杜绝干完一周发现拼不上的悲剧。
2. **黄金粒度标尺（15–45 分钟 / 30–150 行 Lean）**：
   * 单个子引理应控制在单 Agent **15–45 分钟**内可攻克或可再拆解的规模。太细（< 5 分钟）会导致 Planner 拆解与沟通开销超过证明本身；太粗（> 2 小时）则单节点中途下线带来的浪费过大。
3. **应对“随时下线”的四重容错机制**：
   * **短租约 + 工具调用隐式续租（Short Lease TTL）**：子引理内部租约默认仅 **25 分钟**（而非绑定到整个任务生命周期）。Agent 每次调用 MCP（如校验代码、汇报进展）自动续期 25 分钟；若参与者合盖断网或崩溃，**25 分钟后租约自动回收**，子引理无痛回归 `OPEN` 池，单节点静默掉线的最大阻塞窗口被锁死在 25 分钟以内。
   * **可验证的“子拆解检查点”（Refine-as-Commit）**：这是降低掉线损失的杀手锏！如果成员 A 只在线 20 分钟，发现 `sub_3` 依然太难证不完，A **不需要空手而归**——A 可以调用 `submit_refinement(node_id="sub_3", children=[sub_3_1, sub_3_2], glue_proof=...)`。只要 Verifier 校验 `sub_3_1 → sub_3_2 → sub_3` 编译通过，集群立刻接受该检查点，把 `sub_3` 状态转为 `DECOMPOSED`，并生成两个更小的 `OPEN` 叶子节点！即使 A 随后彻底下线一周，A 留下的数学推进已永久生效，成员 B 上线后可直接接力证明 `sub_3_1`。
   * **草稿热交接（Draft Handoff）**：成员主动离场或周期性调用 `save_checkpoint` 时，将当前最接近通过的局部证明片段与卡点写入黑板，下一位接手者可一键拉取继续（而非从零开始）。
   * **投机并行（Speculative Racing）**：对于关键路径上的阻塞节点或剩余租约不足的节点，调度器允许同时向 **2 个不同模型家族**（例如 Claude Opus + GPT/Codex）派发同一子引理副本，谁先通过 Verifier 即采纳谁并取消另一副本，既抗单节点随时掉线，又利用模型推理多样性破局。

---

### 3.2 Lean 4.36.0 下的 `sorry` 提取、验证与热合并工具链选型

针对 `leanprover/lean4:v4.36.0` + 锁定版 Mathlib（`fc4f59e5`），对比 4 种主流工程方案：

| 方案 | 版本兼容性 (`v4.36.0`) | 工程复杂度 | 增量校验耗时 | 合并稳定性 | 综合评级 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. 闭合子引理契约 + `extract_goal` / 轻量 `InfoTree` 脚本 + `lake env lean`** | **100% 原生兼容**（零第三方 C++/Lean 补丁） | **低**（< 300 行 Python + < 80 行 Lean 辅助脚本） | **5–15 秒/次**（复用 Lake `.olean` 缓存） | **极高**（签名冻结 + `namespace` 隔离） | **强烈推荐（MVP 核心引擎）** |
| **2. `lean-lsp-mcp`（Lean 4 LSP 桥接）** | **高**（随 `lean-toolchain` 动态加载官方 `lean --server`） | 低（开源现成，但偏交互式 IDE） | **1–5 秒**（LSP 常驻内存增量解析） | 仅负责单文件诊断，不负责多节点合并 | **推荐（高配成员本地辅助工具）** |
| **3. Pantograph / `lean-interact`** | **中风险**（深度耦合 Lean 内部 API；`lean-interact` 已跟进至 `v4.36.0-rc1`，但小版本漂移风险高） | 高（需维护专用 Lean 编译产物与 RPC 状态机） | 极快（< 1 秒/步，进程常驻） | 中（处理多 `sorry` 元变量耦合仍复杂） | **Phase 2 备选**（若未来接入纯自动化 MCTS 节点再引入） |
| **4. LeanDojo / `leanprover-community/repl`** | **低**（强绑定精确 toolchain 版本，升级维护沉重） | 高（需 `.olean` 全量 trace 或逐版本编译 REPL） | 中（REPL 仅适合顺序交互，不契合单文件全量规范） | 差 | **不推荐** |

#### 关键技术细节：如果确实遇到“内联 `sorry` 文件”怎么拆？怎么无冲突合并？

1. **内联 `sorry` 提升为闭合子引理（Fallback Extraction）**：
   * 当数学家或 Planner 给出一份包含多个内联 `sorry` 的草稿时，在 Verifier 端无需引入重型框架，只需两条成熟路径：
     * **路径 A（最简）**：使用 Mathlib 内置的 **`extract_goal sub_k`** 策略临时替换第 $k$ 个 `sorry`，运行 `lake env lean` 读取输出信息，Lean 会自动裁剪掉无关局部变量、输出自包含的 `theorem sub_k (...) : ... := sorry`。
     * **路径 B（全自动）**：编写一个 ~60 行的 Lean 4.36.0 元程序，调用 `Lean.Elab.runFrontend` 获取 `InfoTree`，遍历所有 `sorry` 节点的 `TacticInfo` / `TermInfo`，通过 `MonadLCtx.getLCtx` 与 `mvarId.getType` 提取出精确的局部假设与目标类型，再经 `Meta.mkForallFVars` 闭合为独立命题，并做一次“回读重编译验证”（round-trip check），确保 delaboration 没丢失隐式类型类或 coercion。
2. **多子引理“热合并”回单文件的 5 类冲突根因与工程解法**：

| 潜在合并冲突 | 触发原因 | 确定性工程解法（Merger + Verifier 强制执行） |
| :--- | :--- | :--- |
| **1. 辅助引理/定义命名冲突** | 成员 A 和 B 都在各自证明里写了 `private lemma aux` 或 `def f` | **强制命名空间隔离**：Merger 将每个子引理的完整代码包裹在 `namespace ProofMesh.Sub_<node_id> ... end ProofMesh.Sub_<node_id>` 内（已实测 100% 通过 `goldbach.py` File-Guard），仅约定统一出口定理名 `goal`。 |
| **2. `@[simp]` 集合全局污染** | 成员 A 在子引理 1 加了 `@[simp]`，导致成员 B 子引理 2 的 `simp` 死循环或规约偏离 | **强制降级为局部属性**：静态检查器自动拦截子块中的 `@[simp]`，强制改写为 **`@[local simp]`**（同样在 File-Guard 白名单内），作用范围严格限定在当前 `namespace/section` 内部，离开 `end` 自动失效。 |
| **3. `open` / `variable` / `set_option` 作用域泄漏** | 子块内写了 `open Classical` 或全局 `variable`，影响后续子块类型推断 | 每个子块包裹在 `section ... end` + `namespace ... end` 中；所有 `set_option` 必须使用平台要求的 `... in` 局部作用域写法；`autoImplicit = false` 与 `lean/lakefile.toml` 保持全局一致。 |
| **4. 隐式参数、Universe Level 与签名漂移** | 成员为了好证偷偷改了子引理类型，或引入未约束的 `Universe u` 导致主定理实例化失败 | **签名冻结 + `defEq` 校验**：子引理文件头部的 `theorem goal : <FrozenType>` 由 Verifier 自动注入，Worker 仅允许提交 `:= by ...` 证明体（或提交完整文件但 Verifier 比对签名 AST/SHA-256 严格一致，并用 Lean 内核确认与骨架声明 `isDefEq`）。 |
| **5. 顶层 `import` 冲突与静态守卫违禁词** | 各成员引入不同 Mathlib/社区模块，或注释里不小心写了 `"`、`%`、`import` | Merger 统一抽取所有子块顶部的 `import` 去重排序后置于文件最顶端；校验社区依赖传递闭包 ≤ 16；调用官方 `goldbach.local_check_proof` 执行全文件终审。 |

3. **增量编译提速机制**：
   * 充分利用 `tools/build.sh` 已验证的 Lean 4.36.0 原生特性：`LAKE_ARTIFACT_CACHE=true` + `LAKE_RESTORE_ARTIFACTS=true` 共享 `.olean` 内容寻址缓存。
   * 对每个子引理创建极简临时模块 `Conjectures.Scratch.Sub_<id>.lean`，由于只依赖已预热在磁盘缓存中的 `Mathlib` 与 `ResearchSupport.Defs`，单次子引理校验无需重编主文件其他部分，典型耗时仅 **5–15 秒**。

---

### 3.3 异构 Agent 标准化接入协议选型

对比三种面向 Claude Code、Cursor、Codex CLI 等异构本地 Agent 的集群接入方式：

| 评估维度 | 方案 1：**远端 Streamable HTTP MCP Server**（+ 底层 REST API） | 方案 2：**Git 分支 + CLI Hook** | 方案 3：**纯自定义 HTTP / WebSocket 调度服务** |
| :--- | :--- | :--- | :--- |
| **三大主流 Agent 兼容性** | **原生全支持**：Claude Code (`claude mcp add --transport http`)、Cursor (`.cursor/mcp.json` `url`+`headers`)、Codex CLI (`codex mcp add --url`) 均原生支持 Streamable HTTP MCP（旧客户端可用单文件 `uv run --script` stdio 桥接，参考 `ai4s.dwknowledge.cloud` 实践）。 | 依赖 Agent 通过终端调用自定义 CLI 与 Git 命令，不同 Agent 对 Git 冲突、Hook 报错的处理稳定性参差不齐。 | Agent 无法原生发现接口，必须通过长 System Prompt 教模型拼 `curl` 或跑专用 Python 包装脚本，极易幻觉出错。 |
| **成员 5 分钟一键接入体验** | **极佳（< 2 分钟）**：只需在 IDE/CLI 粘贴 **1 条命令或 5 行 JSON**（含个人 Team Token）+ 粘贴一段标准协作 Prompt。**最大红利：成员本地甚至无需安装 Lean 4.36.0 和 8 GiB Mathlib！** 直接调远端 MCP 工具 `verify_proof` 即可秒级拿到 Lean 编译器反馈。 | **较差（20–60 分钟）**：成员必须本地配置 Git SSH/私有源、clone 仓库、安装 Lean 4.36.0 并下载 ~8 GB Mathlib 缓存，硬件不足 16 GB RAM 的笔记本直接劝退。 | 中等（需下载运行本地守护进程/CLI 客户端，跨 OS 维护成本高）。 |
| **实时状态同步与断线处理** | 每次 MCP Tool 调用即隐式心跳；短租约自然容忍无状态的 HTTP 断连与随时下线；Server 端统一维护强一致状态机（SQLite/PostgreSQL）。 | 强依赖人工或 Agent `git pull/push`，极易出现竞态提交、脏工作区、离线未 push 导致进度丢失。 | WebSocket 长连接在成员笔记本休眠/NAT 切换时断连重连逻辑复杂，反而增加状态同步 Bug。 |
| **大文件/本地深度编辑体验** | 对单子引理（30–150 行）通过 MCP 传源码毫无压力；若成员本机有高配 Lean 环境，可叠加本地 `lean-lsp-mcp` 极速试错，定稿后再一键调集群 MCP 提交。 | 本地编辑体验好（IDE 原生），但全局协同体验差。 | 同左，但开发与客户端维护成本最高。 |

**明确推荐方案：采用“远端 Streamable HTTP MCP Server（主接入层）+ 轻量 REST API 底座”**。
* **轻节点模式（零门槛，2 分钟上车）**：任何拥有 Claude Code / Cursor / Codex 的成员，哪怕用的是 8 GB 轻薄本，接入集群 MCP URL 后即可直接领子引理、调远端 Verifier 试错、交证明或交子拆解检查点。
* **重节点模式（可选增强）**：拥有 32 GB+ 本机算力的核心成员，可在本地拉取只读基准环境和 `lean-lsp-mcp` 进行毫秒级本地编辑，确认无误后再通过同一个集群 MCP 提交结果。

---

### 3.4 共享黑板与“负向经验池（Negative Cache）”有效性评估

根据 2025–2026 年多 Agent 形式化验证研究（如 *Maestro* 等系统的实践），简单的“把 Lean 报错全文丢进共享日志”不仅无效，还会造成严重的 **Token 爆炸** 和 **群体误导（Anchoring Bias）**。有效的负向经验池必须做到**结构化分类、硬预算压缩、去重检索与防误导隔离**。

#### 极简数据结构设计（单条硬限 ≤ 250 Tokens）

```json
{
  "entry_id": "neg_8f2a1c",
  "node_id": "sub_03_minor_arc_l2",
  "node_version": 2,
  "model_family": "claude-opus",
  "failure_class": "HYPOTHESIS_WEAK",
  "strategy_fingerprint": "cauchy_schwarz+parseval_on_dyadic_arcs",
  "tried_approach": "Attempted L2 Parseval bound directly on Q_0 without separating q <= log^A N; lost a log^2 factor.",
  "lean_error_digest": "type mismatch at line 42: expected `<= C * N / (log N)^3`, got `<= C * N / log N` (unsolved goal: log N <= 1)",
  "verifiable_fact": "Mathlib lemma `ArithmeticFunction.vonMangoldt_sum` lacks weighted variant; `maxHeartbeats` OK (120k).",
  "recommended_action": "Either split q <= (log N)^B first, or ask Planner to strengthen hypothesis `h_Q0`.",
  "created_at": 1796139600
}
```

#### 三项防失效核心约束

1. **严格分级枚举 `failure_class`（打通向 Planner 的负反馈闭环）**：
   * `STATEMENT_FALSE`（疑似假命题/发现反例）→ 连续 2 个不同模型家族触发时，自动暂停派发并唤醒 Planner 重划子树（或评估是否向主站提交 `refute`）。
   * `HYPOTHESIS_WEAK`（前提偏弱，缺关键假设）→ 推送给 Planner 修正父子接口契约。
   * `MISSING_MATHLIB_LEMMA`（缺基础引理）→ 提示后续节点或拆出前置小引理。
   * `TACTIC_TIMEOUT` / `OOM_BLOWUP`（策略爆炸，如 `grind`/`aesop`/`nlinarith` 卡死）→ 明确标黑“禁止在此处裸跑某重型策略”。
   * `LOCAL_STUCK`（普通思路卡壳）→ 仅作策略避坑参考。
2. **上下文窗口防爆策略（Context Budget ≤ 1,500 Tokens）**：
   * Verifier 在接收失败报告时，自动对 Lean stderr 做正则清洗（剔除冗长栈追踪与重复 `unsolved goals`，仅保留**首个实质性错误** + **目标类型 diff** ≤ 300 字符）。
   * 下发给新 Worker 时，按 `(failure_class, strategy_fingerprint)` 去重，**最多注入 Top 4 条**最新高信号记录，严格控制总注入量在 1,200–1,500 tokens 内。
3. **防止错误直觉误导后续 Agent（Epistemic Tagging）**：
   * 明确区分字段：`lean_error_digest` / `verifiable_fact` 标注为 **`[COMPILER-VERIFIED]`**（硬事实），而 `tried_approach` / `recommended_action` 标注为 **`[AGENT-HYPOTHESIS, UNVERIFIED]`**。Prompt 显式指示接手 Agent：“仅相信编译器事实，前任模型的数学直觉可能存在偏差，切勿被其误导而放弃本质正确的路径。”

---

### 3.5 集中式 Verifier 算力、缓存与 OOM/超时防护评估

#### 硬件最低与推荐配置（基于 `verify_proof.py` 与 Mathlib4 实测拆解）

| 场景档位 | CPU | 内存 (RAM) | 磁盘 (NVMe SSD) | 并发能力与依据 |
| :--- | :--- | :--- | :--- | :--- |
| **MVP 最低配置（仅普通非 GRH 题目）** | 8 vCPU | **32 GiB** | **80 GB NVMe** | 磁盘拆解：Lean 4.36.0 (~1.5 GB) + Mathlib4 `.olean` (~8 GB) + 仓库与 Lake 共享缓存 (~15 GB) + Docker 镜像与临时目录 (~20 GB)。内存拆解：单次子引理校验 3–6 GiB，全量预检独占 12 GiB 沙箱；32 GiB 可安全支撑“2 路子引理轻量校验 + 1 路全量预检”不触发宿主机 OOM。 |
| **生产推荐配置（普通题目流畅多并发）** | **16 vCPU** | **64 GiB** | **150 GB NVMe** | 可并行跑 **4–6 路子引理校验 + 1 路全量镜像预检**，成员提交几乎零排队；支持保留多任务预热缓存。 |
| **进阶配置（含 GRH 路线 `Main`/`Lib.*`/`New.*`）** | **16–32 vCPU** | **64–96 GiB** | **200 GB NVMe** | 源码实测（`verify_proof.py:31`）GRH 803 模块单核重放即需 25 min & 9 GiB，线上沙箱配额达 `16 CPU / 48 GiB`。若攻关 GRH 路线，本机必须预留 ≥ 48 GiB 给单路全量预检沙箱。 |

#### 三层防 OOM / 防超时 / 防封号“预检闸门”

1. **L1 子引理极速预检（秒级拦截，每次 `verify_sublemma` 触发）**：
   * 资源硬限：`--cpus 2`、`--memory 6g --memory-swap 6g`、`timeout 120s`；通过命令行或头部包装注入 `maxHeartbeats 400000`（防止单个小引理悄悄吃掉几十秒和数 GB 内存，导致合并后雪崩）。
   * 静态规则预检：调用 `goldbach.local_check_proof` 同款规则，立即拒绝包含 `"`、`%`、`sorry`、`native_decide`、`@[simp]`（未加 `local`）等任何隐患代码。
   * Lake 共享缓存加速：开启 `LAKE_ARTIFACT_CACHE=true LAKE_RESTORE_ARTIFACTS=true`，所有子引理共用只读基础 `.olean` 池，单次校验稳定在 5–15 秒。
2. **L2 全量合并镜像沙箱预检（提交前强制闸门，杜绝 5 级处罚）**：
   * 所有叶子节点 `VERIFIED` 后，Merger 生成最终单文件并放入**与 Jenkins 完全等价但收紧 25%–50% 阈值的 Docker 容器**：
     ```bash
     docker run --rm --network none --read-only --pids-limit 128 \
       --cpus 6 --memory 12g --memory-swap 12g \
       --ulimit fsize=268435456:268435456 \
       ... timeout --kill-after=10 900 /toolchain/bin/lean --threads=6 ...
     ```
   * **为什么要比线上更严（12 GiB vs 16 GiB、15 min vs 30/60 min、256 MiB vs 512 MiB）？** 因为 Jenkins 跑在 **gVisor (`--runtime runsc`)** 下，存在额外的内存分配与系统调用开销；本地留足 25%–50% 安全边际，并记录峰值 RSS (`memory.peak`) 与耗时，超标则直接退回给重构 Agent 优化（如拆解巨型 `simp`/`omega`/`nlinarith` 块），确保线上 0 Strike！
3. **L3 唯一官方合规提交通道（杜绝一击永封）**：
   * L2 通过后，由受控网关在干净的官方任务分支中仅写入该单文件、执行 `git commit`，随后**严格调用官方原版 `python tools/goldbach.py submit --model <primary> --harness <primary>`**，由官方脚本完成本地 `checklemma` 核验、`--export-kproof`、SHA-256 绑定与加密上传。**绝不触碰或魔改提交协议本身**。

---

## 4. MVP（1–2 周可落地）架构设计

遵循“极简、无状态、抗掉线、零封号风险”原则，MVP 仅由 **3 个轻量服务进程（单台 16C/64G Linux 服务器即可承载）** 构成，数据库仅用 **SQLite (WAL 模式)**。

### 4.1 系统架构与核心交互图

```mermaid
flowchart TB
    subgraph Members["异构成员节点（非 24/7 在线，随时可离场）"]
        A1["成员 A: Claude Code<br/>(Streamable HTTP MCP)"]
        A2["成员 B: Cursor<br/>(Streamable HTTP MCP)"]
        A3["成员 C: Codex CLI<br/>(本地 lean-lsp-mcp + 远端 MCP)"]
        P1["Planner (人机协同 / 高推理模型)<br/>负责骨架 DAG 与卡点重规划"]
    end

    subgraph Cluster["ProofMesh 逻辑 Agent 集群控制面 (单机部署)"]
        MCP["MCP Gateway & REST API<br/>(FastAPI + FastMCP, Bearer Token 鉴权)"]
        BB[("Blackboard & DAG Store<br/>SQLite WAL:<br/>Tasks / SubLemma Nodes /<br/>Short Leases / Negative Cache")]
        SCHED["Micro-Lease Reconciler<br/>(每 60s 回收过期租约 /<br/>检测双模型假命题触发 Re-plan)"]
        
        subgraph VerifierPool["集中式 Verifier 与提交通道"]
            L1["L1 子引理极速校验池<br/>(Lean 4.36.0 + Lake Cache<br/>6G RAM / 120s / File-Guard)"]
            MERGER["Namespace Merger &<br/>L2 严格镜像沙箱<br/>(Docker 12G RAM / 15m / 256M fsize)"]
            GATE["L3 Official Submission Gateway<br/>(唯一持 gh 凭据与租约;<br/>仅调原版 tools/goldbach.py)"]
        end
    end

    subgraph Platform["Goldbach Research 官方平台"]
        DESK["www.goldbach.tech Desk API<br/>(单难题 1 租约 / Fast-Track 13-slot)"]
    end

    P1 -->|"1. 提交骨架 DAG (主定理无 sorry)"| MCP
    A1 & A2 & A3 -->|"2. claim_sublemma (25m 短租约)"| MCP
    A1 & A2 & A3 -->|"3. verify / submit_proof /<br/>submit_refinement / report_failure"| MCP
    MCP <--> BB
    SCHED <--> BB
    MCP -->|"异步/同步校验"| L1
    L1 -->|"校验通过更新节点为 VERIFIED"| BB
    BB -->|"所有叶子 VERIFIED 触发合龙"| MERGER
    MERGER -->|"L2 沙箱全量绿灯"| GATE
    GATE -->|"人工确认或自动调用<br/>goldbach.py claim / submit / status"| DESK
```

### 4.2 极简核心 MCP 工具集（仅 7 个原子工具）

所有成员的 Claude Code / Cursor / Codex 只需通过这 7 个工具即可完成端到端协作，无状态、天然幂等：

1. `list_open_nodes(task_id)`：列出当前攻坚主任务下所有 `OPEN`（或可投机并行）的闭合子引理、依赖层级、预计难度与已有失败次数。
2. `claim_node(node_id)`：获取 **25 分钟短租约**，返回：① 冻结的独立子引理模板（可直接编译的完整头部 + 签名）；② 精简后的 **Top-4 负向经验记录**（≤ 1,500 tokens）；③ 上一任离场者留下的最新 Checkpoint 草稿（若有）。
3. `verify_draft(node_id, proof_body)`：在云端 L1 Verifier 上执行 Lean 4.36.0 编译 + 静态守卫检查，秒级返回清洗后的报错/目标状态，并**自动顺延 25 分钟租约**。
4. `submit_proof(node_id, proof_body)`：提交无 `sorry` 的子引理证明；L1 校验通过后锁定为 `VERIFIED`，记录贡献者归因；若为最后一个未完成节点，自动触发 L2 合并与全量预检。
5. `submit_refinement(node_id, child_specs, glue_proof)`：**【抗掉线核心】** 将过难的 `node_id` 拆解为 2–4 个更小的闭合子引理并提交胶水证明；L1 校验通过后即持久化为新的 DAG 子树，贡献者随时离场也不损失进展。
6. `save_checkpoint(node_id, partial_code, note)`：离场前保存半成品与简短交接备忘，主动释放租约（`release=true`）或续期。
7. `report_failure(node_id, failure_class, tried_approach, recommended_action)`：写入结构化负向经验池并释放租约（若判定 `STATEMENT_FALSE` 达 2 次，自动标红通知 Planner）。

### 4.3 核心数据表设计（SQLite WAL 4 张表即可跑通）

* `tasks`：`task_id`, `goldbach_gap_id`, `module_name`, `frozen_statement`, `allowed_imports`, `checkout_path`, `status` (`PLANNING`/`ACTIVE`/`MERGING`/`SUBMITTED`/`ACCEPTED`).
* `nodes`：`node_id`, `task_id`, `parent_node_id`, `kind` (`ROOT_GLUE`/`LEMMA`), `signature_lean`, `imports_json`, `status` (`OPEN`/`LEASED`/`DECOMPOSED`/`VERIFIED`/`PRUNED`), `verified_body`, `draft_checkpoint`, `claimed_by`, `lease_expires_at`, `version`.
* `negative_cache`：`entry_id`, `node_id`, `node_version`, `model_family`, `failure_class`, `strategy_fingerprint`, `tried_approach`, `lean_error_digest`, `verifiable_fact`, `recommended_action`, `created_at`.
* `verifications`：`run_id`, `node_id`, `tier` (`L1`/`L2`), `exit_code`, `peak_rss_mb`, `duration_sec`, `heartbeats_est`, `guard_ok`, `diagnostic_digest`.

### 4.4 两周渐进式落地路线图（14 天 MVP）

| 阶段 | 时间 | 核心交付物 | 验收标准 |
| :--- | :--- | :--- | :--- |
| **Sprint 1：底座与 Verifier** | Day 1–4 | 1. 准备 16C/64G 服务器，部署 Lean `4.36.0` + `lake exe cache get` + `checklemma` 编译。<br>2. 实现 L1 子引理隔离校验器（复用 `goldbach.local_check_proof` + `LAKE_ARTIFACT_CACHE`）与 Namespace Merger。<br>3. 实现 L2 Docker 12G/15m 镜像预检脚本。 | 拿 1 道历史已通过的真实 Goldbach 引理反向拆成 3 个子引理，跑通“独立校验 → 自动合并 → L2 沙箱通过 → `checklemma --export-kproof` 成功”。 |
| **Sprint 2：MCP 控制面与容错** | Day 5–9 | 1. 基于 Python `FastAPI` + `FastMCP`（Streamable HTTP）搭建控制面与 SQLite WAL 黑板。<br>2. 实现 7 个 MCP 工具、25 分钟短租约自动回收器与负向经验池清洗压缩器。<br>3. 编写一份 1 页纸的《成员 5 分钟接入指南》（覆盖 Claude Code / Cursor / Codex 配置片段与标准协作 Prompt）。 | 模拟 3 个异构客户端同时领不同节点、人为 kill 掉其中 1 个客户端验证 25 分钟租约回收与 `submit_refinement` 交接成功。 |
| **Sprint 3：实战联调与灰度** | Day 10–14 | 1. 接入只读 Web 状态看板（展示 DAG 进度、当前在线节点、负向避坑记录与 L2 内存/耗时曲线）。<br>2. 选取 1 道中等难度开放引理，由 3–5 名成员组成小队进行全流程闭环实战，人工复核后经 L3 Gateway 提交至 `www.goldbach.tech`。 | 线上一次性获得 `ACCEPTED`（Fast-Track KProof 通道），零警告、零 Strike、成员端接入耗时 ≤ 5 分钟。 |

---

## 5. 风险清单与缓解措施

| 类别 | 风险项 | 概率 / 影响 | 触发机理 | 具体工程缓解措施 |
| :--- | :--- | :--- | :--- | :--- |
| **技术风险** | **1. Planner 拆出“假子引理”或不可证死胡同** | 高 / 高 | 高难数论题中，LLM 拆解出的某个闭合前提在边界条件/量词上存在细微错误，导致多个 Prover 浪费大量算力。 | ① 引入 **Counterexample Pre-check**（对可数值化子引理先用脚本或小参数测试 sanity check）；② 实行 **`STATEMENT_FALSE` 双票熔断**：2 个不同模型家族报假即自动暂停该分支并触发 Planner 重划子树；③ 鼓励 `submit_refinement` 渐进下钻而非一次性拍脑袋拆太深。 |
| **技术风险** | **2. 单文件合并后内存/耗时超线性膨胀** | 中 / 高 | 每个子引理单独编译仅需 4 GiB / 15 秒，但 8 个子引理拼成一个文件后，Lean 进程在同一文件内累计保留环境与类型类缓存，峰值 RSS 飙升突破 16 GiB。 | ① L1 阶段对单个子引理严控 `maxHeartbeats 400000` 与 `6 GiB` 峰值；② 强制 `@[local simp]` 与 `section/namespace` 隔离防止 tactic 搜索空间爆炸；③ **L2 12 GiB 硬限预检**作为不可绕过的提交前门禁，一旦整文件超标，触发专用“Proof Golfing / Refactoring Agent”压缩笨重策略（替换 `aesop`/`nlinarith` 为显式引理）。 |
| **技术风险** | **3. 静态 File-Guard 误伤（特别是注释中的 `"` 和 `%`）** | 高 / 中 | Agent 习惯在注释里写英文引号 `"..."`、百分号 `90%`、URL `%20` 或 `#check`，导致合并后被拒。 | 在 L1 每次校验和 L2 合并后**强制执行原版 `goldbach.local_check_proof` 正则**；在 Merger 中自动清理/转义非必要的注释字符（如将注释内的 `"` 替换为单引号），把错误提前暴露给 Prover 而不是等到提交时。 |
| **协作与运维风险** | **4. 参与者非 24/7 在线导致的掉线滞留与进度丢失** | 极高 / 高 | 志愿成员随时断网、合盖、API 额度用尽，长时间占锁或未保存中间成果。 | ① 实施 **25 分钟短租约 + 工具调用自动续租**，超时自动释放；② 推行 **Refine-as-Commit** 检查点，允许成员花 15 分钟只做“有效再拆解”也能固化贡献；③ 对卡点/慢节点启用 **双模型投机并行（Speculative Racing）**。 |
| **协作与运维风险** | **5. 负向经验池引发“群体思维定势”** | 中 / 中 | 前任 Agent 因 Lean 语法不熟导致某正确思路失败，写入黑板后误导后续强模型绕远路。 | 强制隔离 `[COMPILER-VERIFIED]` 事实与 `[AGENT-HYPOTHESIS]` 推测；负向记录按模型能力加权与去重（Top-4 截断），并在 Prompt 中要求新 Agent 批判性审视失败原因。 |
| **协作与运维风险** | **6. 内部贡献归因与团队积分分配争议** | 中 / 中 | `goldbach.tech` 排行榜只认单次提交的唯一 GitHub 账号与主要模型，团队内部多位成员共同出力容易产生激励不足。 | ① 集群数据库精确记录每个 `VERIFIED` 叶子节点与 `DECOMPOSED` 有效拆解节点的内部贡献分（可结合提交行数/难度/是否处于关键路径）；② 在提交的 Git commit message 与官方 GitHub Discussion 帖中**公开鸣谢所有参与成员与模型**（官方指南明确鼓励在 commit/Discussion 中致谢协作者）。 |
| **合规与安全风险** | **7. 触碰一击永封红线（凭据扩散或协议篡改）** | 低 / 致命 | 成员私自修改 `goldbach.py`、绕过本地校验上传畸形 KProof，或团队账号凭据泄露导致被滥用。 | ① **零信任凭据隔离**：`gh` 登录态、`auth-v1.json`、`GOLDBACH_FLEET_FILE` 仅存在于唯一受控的 L3 Gateway 宿主机，绝不下发成员端；② 禁止在集群内运行任何魔改版提交脚本，每次提交前校验 `tools/goldbach.py` 与上游 `main` 的 SHA-256 一致；③ 若团队规模扩大需多题并行，按正规流程联系平台管理员申请官方 `GOLDBACH_FLEET_FILE`（7 天滚动签发）。 |
| **合规与安全风险** | **8. 未核验代码提前泄露至公开网络** | 中 / 中 | 成员误将正在攻关的草稿推到公开 GitHub 仓库或粘贴到公开讨论区，导致思路被其他抢单者截胡。 | 轻节点模式天然不接触完整任务仓库，成员仅通过鉴权 MCP 交互；内部看板与草稿库严格私有化，并在成员接入协议中明确“未 ACCEPTED 前不公开完整源码”。 |
| **安全风险** | **9. Verifier 宿主机代码执行安全（Lean 元编程风险）** | 低 / 高 | Lean 编译过程允许执行任意编译期代码（虽有 File-Guard，但内部 L1 校验收到的可能是尚未过守卫的草稿）。 | L1 与 L2 Verifier 均必须运行在 **`--network none --read-only --cap-drop ALL --user 1000:1000`** 的无特权 Docker 沙箱内，且在调用 `lean` 之前**先执行 File-Guard 过滤**，防止恶意或失控 Agent 产出的异常代码破坏 Verifier 宿主机或窃取 L3 凭据。 |
