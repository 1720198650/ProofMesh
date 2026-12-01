"""Line-delimited MCP endpoint, in-process or proxied over HTTP."""

import argparse
import json
import os
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen

from .db import ProofMeshDB
from .rpc import dispatch, error
from .service import ProofMeshService
from .verifier import Verifier


def remote(url, token, message):
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(url, data=json.dumps(message).encode(), headers=headers)
    with urlopen(req, timeout=1100) as response:
        return None if response.status == 202 else json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--db")
    mode.add_argument("--url")
    parser.add_argument("--token", default=os.getenv("PROOFMESH_TOKEN"))
    parser.add_argument("--verifier-backend", choices=("lean", "mock"))
    args = parser.parse_args()
    db = ProofMeshDB(args.db) if args.db else None
    try:
        service = ProofMeshService(db, Verifier(args.verifier_backend)) if db else None
        for line in sys.stdin.buffer:
            try:
                message = json.loads(line)
            except (ValueError, RecursionError):
                response = error(None, -32700, "Parse error")
            else:
                try:
                    response = dispatch(service, message) if service else remote(args.url, args.token, message)
                except (OSError, ValueError, URLError) as exc:
                    print(f"Proxy error: {exc}", file=sys.stderr)
                    response = (None if isinstance(message, dict) and "id" not in message
                                else error(message.get("id") if isinstance(message, dict) else None,
                                           -32603, "Proxy request failed"))
            if response is not None:
                print(json.dumps(response, ensure_ascii=False), flush=True)
    finally:
        if db:
            db.close()


if __name__ == "__main__":
    main()
