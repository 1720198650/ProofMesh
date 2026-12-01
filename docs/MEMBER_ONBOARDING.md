# 五分钟接入 ProofMesh

从管理员处取得私有 MCP URL、团队令牌和任务 ID。下面使用本机演示 URL，远端部署时替换为团队 HTTPS 地址。请通过环境变量或客户端私有配置传入令牌。演示任务 ID 为 `even_sum_bound`。通过 HTTP 或 stdio 代理使用远端 verifier 时，成员电脑无需安装 Lean。

## Claude Code

本机无令牌演示可直接复制：

```sh
claude mcp add --transport http proofmesh http://127.0.0.1:8765/mcp
```

私有服务可在用户级或私有项目的 MCP 配置中写入以下配置。由启动 Claude Code 的环境提供两个变量。

```json
{
  "mcpServers": {
    "proofmesh": {
      "type": "http",
      "url": "${PROOFMESH_URL}",
      "headers": { "Authorization": "Bearer ${PROOFMESH_TOKEN}" }
    }
  }
}
```

打开 `/mcp` 检查连接。[Claude Code MCP 文档](https://code.claude.com/docs/en/mcp)

## Cursor

本机演示可将下列内容放入 `.cursor/mcp.json`，随后在 MCP 设置中启用 ProofMesh。

```json
{
  "mcpServers": {
    "proofmesh": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

远端鉴权也可用下方 stdio 代理配置。先在成员环境安装本包，将 `url` 示例替换为管理员给的实际地址，由启动客户端的环境提供 `PROOFMESH_TOKEN`。

```json
{
  "mcpServers": {
    "proofmesh": {
      "command": "proofmesh-mcp-stdio",
      "args": ["--url", "http://127.0.0.1:8765/mcp"]
    }
  }
}
```

## Codex CLI

```sh
codex mcp add proofmesh --url http://127.0.0.1:8765/mcp
codex mcp list
```

私有服务在已设置 `PROOFMESH_URL` 和 `PROOFMESH_TOKEN` 的 shell 中运行：

```sh
codex mcp add proofmesh --url "$PROOFMESH_URL" --bearer-token-env-var PROOFMESH_TOKEN
```

## Standard Prover System Prompt

将方括号内容替换为实际值，然后复制给成员 Agent。

```text
你是 ProofMesh 的成员证明者。任务 ID 为 [task_id]，你的唯一 agent_id 为 [agent_id]，model_family 为 [family]，harness 为 [client]。
调用 list_open_nodes，认领一个开放的闭合命题。阅读冻结模板、上一份 checkpoint 和 Top-4 失败记录。区分服务器实际编译诊断与成员假设。
只提交证明项，保留原命题和导入约束。先用 verify_draft 检查，再以 submit_proof 提交完整的无 sorry 证明。
如果目标可拆，给出 2–4 个单行闭合子命题和各自唯一的 node_id；在 glue_proof 中用子节点名作为局部假设，通过 submit_refinement 提交。
准备离开时用 save_checkpoint 保存代码、下一步和 release=true。确认某方案失败时用 report_failure 提交具体策略、短诊断与建议，该工具会立即释放租约。
若租约失效，重新查看节点状态。仅使用团队内部 MCP，真实未核验证明、官方凭据和租约保留在私有环境。
```

## 团队令牌与交接

向规划者领取自己的 prover 令牌，存入客户端的 `PROOFMESH_TOKEN`。例如成员 alice 用 `alice` 或 `alice:cursor` 认领，后续提交使用同一个 agent_id。草稿和提交都可携带局部 Lean 声明 `helpers`。拆分时把每个子目标的多行闭合命题原样放入 `statement`，胶水可直接引用子节点 ID。

节点进入 NEEDS_REPLAN 时，将节点 ID 和失败依据交给规划者。规划者在较高配 Linux 节点使用 `replan_node` 替换旧分支。重新查看开放节点后再认领。网关使用 `proofmesh-import-gap` 导入题目，L2 可启用 toolkit 的 `check_guards.py`。成员只需连接团队 MCP。
