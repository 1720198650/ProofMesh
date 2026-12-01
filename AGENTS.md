# ProofMesh 仓库约定

- Python 3.11+ 标准库是唯一运行时依赖。pytest 仅用于开发。保留根目录的 `feasibility_report.md`。
- `db.py` 管理 SQLite WAL 和事务，`service.py` 负责认领、提交和状态转换。HTTP 与 stdio 共用 `rpc.py` 的角色工具契约。Planner 可通过 MCP、服务或 REST 建题。
- 每个节点是闭合命题。定理名、命题与导入在领取前冻结，成员提交 Lean 证明项。子节点和已检查的胶水证明必须在同一事务写入。
- 编译期间释放数据库写锁。写回时检查持有者、到期时间和认领轮次。保留断线草稿、编译归因和当前版本的失败记录。
- `guard.py` 是静态规则入口，`verifier.py` 负责 L1/L2，`merger.py` 负责子先父后的隔离拼装。区分 mock、真实 Lean、容器预检和平台权威核验。
- 禁止加入真实未核验证明、工作目录、租约、令牌或 KProof。官方提交只经过受控网关和官方工具。不要给普通成员暴露上传接口。
- 从仓库根目录运行 `pytest -q` 和 `python3 examples/run_demo.py`。HTTP 测试需要本地回环端口。示例用 `Conjectures.Demo.EvenSumBound`。
