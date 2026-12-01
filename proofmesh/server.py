"""Threaded stateless MCP/REST server and lease reconciler."""

import argparse
import hmac
import json
import logging
import os
import re
from pathlib import Path
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .dashboard import PAGE
from .db import ProofMeshDB
from .demo_task import seed_demo
from .rpc import dispatch, error
from .service import ProofMeshService, authenticated_as, member_identifier
from .verifier import Verifier


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        logging.getLogger(__name__).debug(fmt, *args)

    def reply(self, status, value=None, *, html=False):
        data = b"" if value is None else (value.encode() if html else json.dumps(value, ensure_ascii=False).encode())
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        if status == 405:
            self.send_header("Allow", "POST")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def allowed(self):
        origin = self.headers.get("Origin")
        if origin and origin not in self.server.origins:
            self.reply(403, {"error": "origin denied"})
            return False
        self.role, self.member_id = "planner", None
        if self.server.credentials:
            supplied = self.headers.get("Authorization", "").encode()
            matched = None
            for secret, identity in self.server.credentials.items():
                if hmac.compare_digest(supplied, ("Bearer " + secret).encode()):
                    matched = identity
            if matched is None:
                self.reply(401, {"error": "bearer token required"})
                return False
            self.role, self.member_id = matched
        return True

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            return self.reply(200, PAGE, html=True)
        if not self.allowed():
            return
        service = self.server.service
        if path == "/api/health":
            return self.reply(200, {"ok": True, "backend": service.verifier.backend,
                                    "role": self.role, "member_id": self.member_id})
        if path == "/api/leaderboard":
            return self.reply(200, service.get_leaderboard())
        if path == "/api/tasks":
            return self.reply(200, service.list_tasks())
        if path == "/mcp":
            return self.reply(405)
        parts = path.strip("/").split("/")
        try:
            if path == "/api/dispatch/queue":
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                return self.reply(200, service.get_dispatch_queue(
                    model_family=query.get("model_family", ["unknown"])[0], required_tags=query.get("required_tags"),
                    limit=int(query.get("limit", ["50"])[0])))
            if parts[:2] == ["api", "tasks"]:
                if len(parts) == 3:
                    return self.reply(200, service.get_task_overview(parts[2]))
                if len(parts) == 4 and parts[3] == "verifications":
                    return self.reply(200, service.list_verifications(parts[2]))
                if len(parts) == 4 and parts[3] == "merged":
                    return self.reply(200, service.get_merged_proof(parts[2]))
                if len(parts) == 4 and parts[3] == "credits":
                    return self.reply(200, service.get_task_credits(parts[2]))
        except ValueError as exc:
            return self.reply(400, {"error": str(exc)})
        except KeyError:
            pass
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        node_route = re.fullmatch(r"/api/tasks/([^/]+)/nodes/([^/]+)/(replan|guidance|release)", path)
        policy_route = re.fullmatch(r"/api/tasks/([^/]+)/policy", path)
        if path not in ("/mcp", "/api/tasks") and not (node_route or policy_route):
            return self.reply(404, {"error": "not found"})
        if path != "/mcp" and self.role not in ("planner", "admin"):
            return self.reply(403, {"error": "planner role required"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "expected application/json"})
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 <= length <= 16 * 1024 * 1024:
                return self.reply(413, {"error": "request too large"})
            data = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            return self.reply(400, error(None, -32700, "Parse error"))
        service = self.server.service
        if path == "/mcp":
            response = dispatch(service, data, member_id=self.member_id, role=self.role)
            return self.reply(202 if response is None else 200, response)
        try:
            with authenticated_as(self.role, self.member_id):
                if policy_route:
                    return self.reply(200, service.update_task_policy(policy_route[1], **data))
                if node_route:
                    task_id, node_id, action = node_route.groups()
                    with service.db.transaction(write=False) as conn:
                        if service._node(conn, node_id)["task_id"] != task_id:
                            raise KeyError(node_id)
                    tool = {"replan": service.replan_node, "guidance": service.set_node_guidance,
                            "release": service.force_release_node}[action]
                    return self.reply(200, tool(node_id, **data))
                task = service.create_task(**data)
                self.reply(201, task)
        except PermissionError as exc:
            self.reply(403, {"error": str(exc)})
        except KeyError:
            self.reply(404, {"error": "not found"})
        except (ValueError, TypeError, sqlite3.IntegrityError) as exc:
            self.reply(400, {"error": str(exc)})


class ProofMeshHTTPServer(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, address, service, token=None, tokens=None):
        self.credentials = {}
        if tokens is not None:
            if not isinstance(tokens, dict) or not tokens:
                raise ValueError("expected a nonempty token map")
            for secret, identity in tokens.items():
                if not isinstance(identity, dict):
                    raise ValueError("invalid token identity")
                member = identity.get("member_id")
                role = identity.get("role")
                member_identifier(member)
                if not isinstance(secret, str) or not secret or role not in ("prover", "planner", "admin") or secret == token:
                    raise ValueError("invalid or conflicting member credential")
                self.credentials[secret] = (role, member)
        if token:
            self.credentials[token] = ("planner", None)
        super().__init__(address, Handler)
        self.service = service
        self.origins = {f"http://{host}:{self.server_port}" for host in ("localhost", "127.0.0.1", address[0])}
        origin = os.getenv("PROOFMESH_ORIGIN")
        if origin:
            self.origins.add(origin)
        self.stop_reconciler = threading.Event()
        self.worker = threading.Thread(target=self._reconcile, daemon=True, name="lease-reconciler")
        self.worker.start()

    def _reconcile(self):
        interval = min(30, max(1, self.service.db.lease_ttl // 3))
        while not self.stop_reconciler.wait(interval):
            self.service.db.reclaim_expired_leases()

    def server_close(self):
        if hasattr(self, "worker"):
            self.stop_reconciler.set()
            self.worker.join()
        super().server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="proofmesh.sqlite3")
    parser.add_argument("--lease-ttl", type=int)
    parser.add_argument("--verifier-backend", choices=("lean", "mock"))
    parser.add_argument("--l1-timeout", type=int, help="local compiler timeout in seconds")
    parser.add_argument("--l2-timeout", type=int, help="Docker preflight timeout in seconds")
    parser.add_argument("--max-concurrent-checks", type=int, help="maximum concurrent compiler processes")
    parser.add_argument("--token", default=os.environ.get("PROOFMESH_TOKEN"))
    parser.add_argument("--tokens-file", default=os.getenv("PROOFMESH_TOKENS_FILE"))
    parser.add_argument("--seed-demo", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    raw = Path(args.tokens_file).read_text() if args.tokens_file else os.getenv("PROOFMESH_TOKENS")
    tokens = json.loads(raw) if raw is not None else None
    if raw is not None and not isinstance(tokens, dict):
        parser.error("expected token map")
    db = ProofMeshDB(args.db, args.lease_ttl)
    try:
        service = ProofMeshService(db, Verifier(args.verifier_backend, max_concurrency=args.max_concurrent_checks,
                                                l1_timeout=args.l1_timeout, l2_timeout=args.l2_timeout))
        if args.seed_demo:
            seed_demo(service)
        with ProofMeshHTTPServer((args.host, args.port), service, args.token, tokens) as server:
            logging.info("ProofMesh listening on %s:%d (%s)", args.host, server.server_port, service.verifier.backend)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        db.close()


if __name__ == "__main__":
    main()
