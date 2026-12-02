"""Operator commands for a local or HTTP ProofMesh blackboard."""

import argparse
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener

from . import import_gap, server, worker
from .db import ProofMeshDB
from .service import ProofMeshService, member_identifier
from .smoke import run_smoke
from .verifier import Verifier
from .verifier_pool import pool_status


def print_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def doctor(args):
    checks = {}

    def check(name, ok, detail):
        checks[name] = {"ok": bool(ok), "detail": str(detail)}

    check("python", sys.version_info >= (3, 11), sys.version.split()[0])
    project = args.lean_project or os.getenv("PROOFMESH_LEAN_PROJECT")
    lake = shutil.which("lake")
    check("lake", lake, lake or "not found")
    version = "lake not found"
    compiled = False
    if lake:
        try:
            result = subprocess.run([lake, "env", "lean", "--version"], cwd=project,
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
            version = result.stdout.strip() or f"exit {result.returncode}"
            compiled = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired) as exc:
            version = str(exc)
    check("lean_version", compiled, version)
    pinned = compiled and re.search(r"\bversion 4\.36\.0(?=[, )]|$)", version)
    check("pinned_4.36.0", pinned, "Lean 4.36.0")
    cache = None
    if project:
        root = Path(project)
        for build in (root / ".lake/packages/mathlib", root):
            candidate = build / ".lake/build/lib/lean/Mathlib.olean"
            if candidate.is_file():
                cache = candidate
                break
    check("mathlib_cache", cache, cache or "Mathlib.olean not found")
    project_ok = bool(project and any((Path(project) / f).is_file() for f in ("lakefile.lean", "lakefile.toml")))
    check("lean_project", project_ok, project or "not configured")
    docker = shutil.which("docker")
    check("docker", docker, docker or "not found")
    image = os.getenv("PROOFMESH_L2_IMAGE")
    check("l2_image", image, image or "PROOFMESH_L2_IMAGE not configured")
    for name, arg, env, files in (
        ("goldbach_repo", args.goldbach_repo, "PROOFMESH_GOLDBACH_REPO",
         ("tools/goldbach.py", ".github/scripts/outside-guard.mjs")),
        ("toolkit_dir", args.toolkit_dir, "PROOFMESH_TOOLKIT_DIR", ("scripts/check_guards.py",)),
    ):
        path = arg or os.getenv(env)
        missing = [f for f in files if not path or not (Path(path) / f).is_file()]
        check(name, not missing, ("missing " + ", ".join(missing)) if path and missing else path or "not configured")
    required = ["python"]
    if args.lean_project:
        required.extend(["lean_project", "pinned_4.36.0", "mathlib_cache"])
    required.extend(name for name in ("goldbach_repo", "toolkit_dir") if getattr(args, name))
    ok = all(checks[name]["ok"] for name in required)
    if args.json:
        print_json({"ok": ok, "checks": checks})
    else:
        for name, item in checks.items():
            status = "OK" if item["ok"] else ("FAIL" if name in required else "WARN")
            print(f"{status:4}  {name:16}  {' '.join(item['detail'].splitlines())}")
    return 0 if ok else 1


def atomic_write(path, content, *, replace=True):
    # mkstemp creates a private file. Publish only after writing and closing it.
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".proofmesh-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            # os.fchmod is POSIX-only: on Windows the attribute does not exist at all,
            # which made every CLI path raise AttributeError. mkstemp already hands back
            # a 0600 file on POSIX, and Windows has no descriptor-level mode to set, so
            # only tighten where the call exists.
            if hasattr(os, "fchmod"):
                os.fchmod(out.fileno(), 0o600)
            out.write(content)
        if replace:
            os.replace(temp, path)
        else:
            os.link(temp, path)  # Atomic no-clobber, including concurrent invocations.
    finally:
        Path(temp).unlink(missing_ok=True)


def init_tokens(args):
    members = {}
    for role, names in (("planner", args.planner), ("prover", args.provers), ("admin", args.admins),
                        ("verifier", args.verifiers)):
        if names is None:
            continue
        for name in names.split(","):
            member = member_identifier(name.strip())
            if member in members:
                raise ValueError("member names must be unique")
            members[member] = role
    tokens = {"pm_" + secrets.token_urlsafe(32): {"member_id": member, "role": role} for member, role in members.items()}
    content = json.dumps(tokens, ensure_ascii=False, indent=2)
    try:
        atomic_write(args.out, content + "\n", replace=args.force)
    except FileExistsError:
        raise ValueError(f"{args.out} already exists (use --force to replace it)") from None
    if args.print_secrets:
        print(content)
    else:
        print(args.out)
        for identity in tokens.values():
            print(identity["role"], identity["member_id"])


def read_payload(args, resource=""):
    task = getattr(args, "task_id", None)
    if args.url:
        if urlsplit(args.url).scheme not in {"http", "https"}:
            raise ValueError("expected an HTTP(S) server URL")
        paths = {"verifiers": "/api/verifiers", "leaderboard": "/api/leaderboard", "dispatch-queue": "/api/dispatch/queue"}
        url = args.url.rstrip("/") + paths.get(resource, "/api/tasks")
        if task is not None:
            url += "/" + quote(task, safe="")
        if resource and task is not None:
            url += "/" + resource
        headers = {"Authorization": "Bearer " + args.token} if args.token else {}
        with build_opener(import_gap.NoRedirect).open(Request(url, headers=headers), timeout=30) as response:
            return json.load(response)
    if not args.db.is_file():
        raise ValueError(f"database does not exist: {args.db}")
    with closing(ProofMeshDB(args.db)) as db:
        if resource == "verifiers":
            with db.transaction(write=False) as conn:
                host = conn.execute("SELECT mode,backend,worker_stale_seconds FROM verifier_host").fetchone()
            if host:
                return pool_status(db, *host)
            return ProofMeshService(db).get_cluster_verifiers()
        if resource == "dispatch-queue":
            with db.transaction(write=False) as conn:
                backends = [row[0] for row in conn.execute(
                    "SELECT DISTINCT backend FROM tasks WHERE status='ACTIVE' AND dispatch_enabled=1")]
            verifier = Verifier(backends[0] if len(backends) == 1 else None)
            return ProofMeshService(db, verifier).get_dispatch_queue()
        service = ProofMeshService(db)
        if resource == "leaderboard":
            return service.get_leaderboard()
        if task is None:
            return service.list_tasks()
        method = {"": service.get_task_overview, "merged": service.get_merged_proof, "credits": service.get_task_credits}
        return method[resource](task)


def status(args):
    data = read_payload(args)
    if args.task_id is None:
        if args.json:
            print_json(data)
        else:
            for task in data:
                fields = [task["task_id"], task["module_name"], task["status"], task["backend"]]
                if "priority" in task:
                    fields.extend([f"owner={task['owner_planner'] or '—'}", f"priority={task['priority']}",
                                   f"open={task['open_nodes']}", f"leased={task['leased_nodes']}"])
                print(*fields, sep="  ")
            if not data:
                print("No tasks")
        return
    counts = Counter(node["status"] for node in data["nodes"])
    now = time.time()
    leases, alerts, deps = [], [], {}
    for node in data["nodes"]:
        key = node["node_id"]
        if node["status"] == "LEASED" and node["lease_expires_at"] > now:
            leases.append(dict(node_id=key, holder=node["claimed_by"],
                               remaining_seconds=math.ceil(node["lease_expires_at"] - now)))
        if node["status"] == "NEEDS_REPLAN":
            alerts.append(key)
        if node["depends_on"]:
            deps[key] = node["depends_on"]
    states = ("OPEN", "LEASED", "DECOMPOSED", "VERIFIED", "NEEDS_REPLAN", "PRUNED")
    counts = {state: counts[state] for state in states}
    if args.json:
        print_json({"task_id": data["task_id"], "module_name": data["module_name"], "status": data["status"],
                    "backend": data["backend"], "merge_error": data["merge_error"], "node_counts": counts,
                    "active_leases": leases, "needs_replan": alerts, "depends_on": deps})
        return
    print(f"{data['task_id']}  {data['module_name']}  {data['backend']}  {data['status']}")
    if data["merge_error"]:
        print(data["merge_error"])
    print("  ".join(f"{key}={value}" for key, value in counts.items()))
    for lease in leases:
        print("lease {node_id}  {holder}  {remaining_seconds}s".format(**lease))
    for key in alerts:
        print("NEEDS_REPLAN", key)
    for key, nodes in deps.items():
        print(key, "depends_on", ", ".join(nodes))


def export_merged(args):
    merged = read_payload(args, "merged")
    source = merged["merged_source"]
    if not source:
        raise ValueError(merged["merge_error"] or f"{args.task_id} has no merged proof ({merged['status']})")
    if args.check_axioms:
        verifier = Verifier("lean", project_dir=args.lean_project)
        result = verifier.check_axioms(source, merged["module_name"], allowed_imports=merged["allowed_imports"])
        if not result.ok:
            raise ValueError("axiom check failed: " + result.lean_error_digest)
    if args.out:
        atomic_write(args.out, source)
    else:
        sys.stdout.write(source)


def credits(args):
    data = read_payload(args, "credits")
    if args.json:
        print_json(data)
    else:
        print(data["attribution_markdown"])


def leaderboard(args):
    data = read_payload(args, "leaderboard")
    if args.json:
        print_json(data)
    else:
        print(data["leaderboard_markdown"])


def dispatch_queue(args):
    data = read_payload(args, "dispatch-queue")
    if args.json:
        print_json(data)
        return
    print(f"Dispatch queue ({data['backend']})")
    for rank, node in enumerate(data["queue"], 1):
        print(rank, node["task_id"], node["node_id"], f"priority={node['priority']}",
              f"load={node['fair_share_load']:.3f}", sep="  ")
    if not data["queue"]:
        print("No claimable open nodes")


def verifiers(args):
    data = read_payload(args, "verifiers")
    if args.json:
        print_json(data)
        return
    print(f"Verifier pool ({data['verifier_mode']}, {data['backend']}), online: {data['online_workers']}")
    print("  ".join(f"{name}={count}" for name, count in data["jobs"].items()))
    for w in data["workers"]:
        print(w["worker_id"], w["status"], w["backend"], f"{w['active_jobs']}/{w['max_concurrency']} slots",
              f"completed={w['jobs_completed']}", f"failed={w['jobs_failed']}", sep="  ")


def smoke_test(args):
    start = time.monotonic()
    if args.backend == "lean" and shutil.which("lake") is None:
        # Fail with something an operator can act on. Letting the call raise instead
        # surfaces as "[WinError 2] The system cannot find the file specified" on
        # Windows, which does not name the missing toolchain.
        print(f"FAIL {args.backend} {time.monotonic() - start:.2f}s  lake is not on PATH")
        return 1
    try:
        run_smoke(args.backend, args.lean_project)
    except Exception as exc:
        print(f"FAIL {args.backend} {time.monotonic() - start:.2f}s  {' '.join(str(exc).split())}")
        return 1
    print(f"PASS {args.backend} {time.monotonic() - start:.2f}s")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "verifier-worker":
        return worker.main(argv[1:])
    if argv and argv[0] == "serve":
        return server.main(argv[1:])
    if argv and argv[0] == "import-gap":
        return import_gap.main(argv[1:])
    parser = argparse.ArgumentParser(prog="proofmesh", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verifier-worker", help="run an outbound verifier worker")
    commands.add_parser("serve", help="start the HTTP and MCP server")
    commands.add_parser("import-gap", help="import a Goldbach lease")
    p = commands.add_parser("doctor", help="inspect the verifier environment")
    p.add_argument("--lean-project", type=Path)
    p.add_argument("--goldbach-repo", type=Path)
    p.add_argument("--toolkit-dir", type=Path)
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=doctor)
    p = commands.add_parser("init-tokens", help="generate private member credentials")
    p.add_argument("--planner", required=True)
    p.add_argument("--provers")
    p.add_argument("--admins")
    p.add_argument("--verifiers")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--force", action="store_true")
    p.add_argument("--print-secrets", action="store_true")
    p.set_defaults(run=init_tokens)
    for command, handler in (("status", status), ("export-merged", export_merged),
                             ("credits", credits), ("leaderboard", leaderboard), ("verifiers", verifiers),
                             ("dispatch-queue", dispatch_queue)):
        p = commands.add_parser(command)
        if command not in ("leaderboard", "dispatch-queue", "verifiers"):
            p.add_argument("task_id", nargs="?" if command == "status" else None)
        source = p.add_mutually_exclusive_group(required=True)
        source.add_argument("--db", type=Path)
        source.add_argument("--url", help="base URL of the ProofMesh server")
        p.add_argument("--token", default=os.getenv("PROOFMESH_TOKEN"))
        if command == "export-merged":
            p.add_argument("--out", type=Path)
            p.add_argument("--check-axioms", action="store_true")
            p.add_argument("--lean-project", type=Path)
        else:
            p.add_argument("--json", action="store_true")
        p.set_defaults(run=handler)
    p = commands.add_parser("smoke-test", help="exercise MCP, verification and merge on a temporary server")
    p.add_argument("--backend", choices=("mock", "lean"), default="mock")
    p.add_argument("--lean-project", type=Path)
    p.set_defaults(run=smoke_test)
    args = parser.parse_args(argv)
    try:
        return args.run(args) or 0
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(f"proofmesh: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
