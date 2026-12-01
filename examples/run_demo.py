"""Drive three simulated contributors through the real HTTP MCP transport."""

import argparse
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from proofmesh.db import ProofMeshDB
from proofmesh.demo_task import MODULE, TASK, seed_demo
from proofmesh.guard import check_lean_source
from proofmesh.server import ProofMeshHTTPServer
from proofmesh.service import ProofMeshService
from proofmesh.verifier import Verifier


class Client:
    def __init__(self, base, agent_id, family):
        self.base = base
        self.agent_id = agent_id
        self.family = family
        self.counter = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": agent_id, "version": "1"}})
        self.rpc("notifications/initialized", {}, notify=True)

    def rpc(self, method, params, *, notify=False):
        self.counter += 1
        packet = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            packet["id"] = self.counter
        request = Request(self.base + "/mcp", data=json.dumps(packet).encode(),
                          headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        with urlopen(request, timeout=180) as response:
            if notify:
                assert response.status == 202 and not response.read()
                return
            reply = json.load(response)
        assert reply["id"] == self.counter and "result" in reply, reply
        return reply["result"]

    def call(self, tool, *, expect_error=False, **args):
        if tool != "list_open_nodes":
            args["agent_id"] = self.agent_id
        if tool == "claim_node":
            args.update(model_family=self.family, harness=self.agent_id)
        result = self.rpc("tools/call", {"name": tool, "arguments": args})
        assert result["isError"] == expect_error, result
        payload = result["content"][0]["text"]
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"{tool}: {payload}") from exc


def fetch(base, tail):
    with urlopen(f"{base}/api/tasks/{TASK}{tail}", timeout=5) as response:
        return json.load(response)


def run_flow(base):
    claude = Client(base, "claude-code", "claude")
    assert len(claude.call("list_open_nodes", task_id=TASK)) == 2
    claude.call("claim_node", node_id="sub_1")
    failed = claude.call("verify_draft", node_id="sub_1", proof_body="by\n  fail", expect_error=True)
    assert not failed["ok"]
    released = claude.call("report_failure", node_id="sub_1", failure_class="LOCAL_STUCK",
                           tried_approach="Direct proof stopped before establishing an intermediate bound.",
                           strategy_fingerprint="direct", lean_error_digest=failed["lean_error_digest"],
                           recommended_action="Split at 4.")
    assert released["status"] == "OPEN"
    # Failure reports release immediately. Claim again, then vanish without a release.
    claude.call("claim_node", node_id="sub_1")
    deadline = time.monotonic() + 6
    while True:
        state = next(n["status"] for n in fetch(base, "")["nodes"] if n["node_id"] == "sub_1")
        if state == "OPEN":
            break
        assert time.monotonic() < deadline, "background reconciler did not recover the lease"
        time.sleep(0.1)
    cursor = Client(base, "cursor", "cursor-demo")
    handoff = cursor.call("claim_node", node_id="sub_1")
    assert handoff["negative_cache"][0]["strategy_fingerprint"] == "direct"
    cursor.call("submit_refinement", node_id="sub_1", child_specs=[
        {"node_id": "sub_1_a", "statement": "2 + 2 ≤ 4"}, {"node_id": "sub_1_b", "statement": "4 ≤ 6"}],
        glue_proof="by\n  exact Nat.le_trans sub_1_a sub_1_b")
    # A new client session resumes later. The committed refinement lives on the server.
    codex = Client(base, "codex", "gpt")
    cursor = Client(base, "cursor", "cursor-demo")
    for agent, node in [(codex, "sub_1_a"), (cursor, "sub_1_b"), (codex, "sub_2")]:
        agent.call("claim_node", node_id=node)
        agent.call("verify_draft", node_id=node, proof_body="by decide")
        agent.call("submit_proof", node_id=node, proof_body="by decide")
    merged = fetch(base, "/merged")
    assert merged["status"] in ("MERGED", "PREFLIGHT_PASSED"), merged
    source = merged["merged_source"]
    guard = check_lean_source(source, allow_sorry=False, forbid_global_simp=True,
                              allowed_imports=set(handoff.get("allowed_imports", ())), target_module=MODULE)
    assert guard.ok and guard.theorem_count == 5, guard
    return merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verifier-backend", choices=("mock", "lean"), default="mock")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        db = ProofMeshDB(Path(tmp, "demo.sqlite3"), lease_ttl=1)
        try:
            service = ProofMeshService(db, Verifier(args.verifier_backend))
            seed_demo(service)
            with ProofMeshHTTPServer(("127.0.0.1", 0), service) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    merged = run_flow(f"http://127.0.0.1:{server.server_port}")
                finally:
                    server.shutdown()
                    thread.join()
            print(f"{MODULE} | backend={merged['backend']} | {merged['status']}")
            print("3 HTTP MCP clients · 1 expired lease reclaimed · 1 failure handed off")
            print("1 refinement committed · 3 verified leaves · 5 declarations passed file guard\n")
            print(merged["merged_source"], end="")
        finally:
            db.close()


if __name__ == "__main__":
    main()
