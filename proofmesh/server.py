"""Threaded stateless MCP/REST server and lease reconciler."""

import argparse
import hmac
import json
import logging
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .dashboard import PAGE
from .db import ProofMeshDB
from .demo_task import seed_demo
from .rpc import dispatch, error
from .service import ProofMeshService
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
        token = self.server.token
        if token and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer " + token).encode()):
            self.reply(401, {"error": "bearer token required"})
            return False
        return True

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            return self.reply(200, PAGE, html=True)
        if not self.allowed():
            return
        service = self.server.service
        if path == "/api/health":
            return self.reply(200, {"ok": True, "backend": service.verifier.backend})
        if path == "/api/tasks":
            return self.reply(200, service.list_tasks())
        if path == "/mcp":
            return self.reply(405)
        parts = path.strip("/").split("/")
        try:
            if parts[:2] == ["api", "tasks"]:
                if len(parts) == 3:
                    return self.reply(200, service.get_task_overview(parts[2]))
                if len(parts) == 4 and parts[3] == "merged":
                    return self.reply(200, service.get_merged_proof(parts[2]))
        except KeyError:
            pass
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        if path not in ("/mcp", "/api/tasks"):
            return self.reply(404, {"error": "not found"})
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
            response = dispatch(service, data)
            return self.reply(202 if response is None else 200, response)
        try:
            task = service.create_task(**data)
            self.reply(201, task)
        except (ValueError, TypeError, sqlite3.IntegrityError) as exc:
            self.reply(400, {"error": str(exc)})


class ProofMeshHTTPServer(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, address, service, token=None):
        super().__init__(address, Handler)
        self.service = service
        self.token = token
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="proofmesh.sqlite3")
    parser.add_argument("--lease-ttl", type=int)
    parser.add_argument("--verifier-backend", choices=("lean", "mock"))
    parser.add_argument("--max-concurrent-checks", type=int, help="maximum concurrent compiler processes")
    parser.add_argument("--token", default=os.environ.get("PROOFMESH_TOKEN"))
    parser.add_argument("--seed-demo", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    db = ProofMeshDB(args.db, args.lease_ttl)
    try:
        service = ProofMeshService(db, Verifier(args.verifier_backend, max_concurrency=args.max_concurrent_checks))
        if args.seed_demo:
            seed_demo(service)
        with ProofMeshHTTPServer((args.host, args.port), service, args.token) as server:
            logging.info("ProofMesh listening on %s:%d (%s)", args.host, server.server_port, service.verifier.backend)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        db.close()


if __name__ == "__main__":
    main()
