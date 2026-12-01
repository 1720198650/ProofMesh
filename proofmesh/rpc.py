"""Shared stateless JSON-RPC dispatcher for HTTP and stdio."""

import inspect
import json
import sqlite3

from . import __version__
from .db import FAILURE_CLASSES
from .service import ProofMeshService

DESCRIPTIONS = {
    "list_open_nodes": "List claimable nodes in a task.",
    "claim_node": "Lease an open node and fetch its standalone template, failure history and checkpoint.",
    "verify_draft": "Check a proof term against the frozen signature and renew the lease. Drafts may use sorry.",
    "submit_proof": "Strictly check a complete proof term and commit a leaf.",
    "submit_refinement": "Commit 2–4 closed child propositions and a proof term using their node IDs as hypotheses.",
    "save_checkpoint": "Save a partial proof term and handoff note, optionally releasing the lease.",
    "report_failure": "Record a bounded failure report and release the lease.",
}
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
CHILD_SCHEMA = {
    "type": "object", "required": ["node_id", "statement"], "additionalProperties": False,
    "properties": {"node_id": {"type": "string"}, "statement": {"type": "string"},
                   "imports": {"type": "array", "items": {"type": "string"}}},
}


def tool_definition(name):
    params = inspect.signature(getattr(ProofMeshService, name)).parameters
    fields, required = {}, []
    for key, param in params.items():
        if key == "self":
            continue
        schema = {"type": "string"}
        if key == "child_specs":
            schema = {"type": "array", "items": CHILD_SCHEMA, "minItems": 2, "maxItems": 4}
        elif key == "helpers":
            schema["description"] = "Node-local Lean declarations available to the proof term."
        elif key == "release":
            schema = {"type": "boolean"}
        elif key in ("available_minutes", "max_verify_attempts"):
            schema = {"type": "integer", "minimum": 1, "maximum": 1440 if key == "available_minutes" else 100}
        elif key == "failure_class":
            schema["enum"] = list(FAILURE_CLASSES)
        if param.default is inspect.Parameter.empty:
            required.append(key)
        elif param.default is not None:
            schema["default"] = param.default
        fields[key] = schema
    return dict(name=name, description=DESCRIPTIONS[name], inputSchema=dict(
        type="object", properties=fields, required=required, additionalProperties=False))


def error(rpc_id, code, message):
    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}}


def dispatch(service, message, *, member_id=None):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return error(None, -32600, "Invalid Request")
    method = message["method"]
    if "id" not in message:
        return None
    rpc_id = message["id"]
    if type(rpc_id) not in (int, str):
        return error(None, -32600, "Invalid request id")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return error(rpc_id, -32602, "Expected object params")
    if method == "initialize":
        version = params.get("protocolVersion")
        result = dict(protocolVersion=version if version in VERSIONS else VERSIONS[0],
                      capabilities={"tools": {}}, serverInfo={"name": "ProofMesh", "version": __version__})
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [tool_definition(name) for name in DESCRIPTIONS]}
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in DESCRIPTIONS or not isinstance(args, dict):
            return error(rpc_id, -32602, "Unknown tool or invalid arguments")
        tool = getattr(service, name)
        try:
            inspect.signature(tool).bind(**args)
        except TypeError as exc:
            return error(rpc_id, -32602, str(exc))
        if member_id is not None and "agent_id" in args:
            agent = args["agent_id"]
            if not isinstance(agent, str) or (agent != member_id and not agent.startswith(member_id + ":")):
                return error(rpc_id, -32003, "agent_id does not belong to authenticated member")
        try:
            value = tool(**args)
            result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": False}
            if isinstance(value, dict) and value.get("ok") is False:
                result["isError"] = True
        except (KeyError, ValueError, TypeError, sqlite3.IntegrityError) as exc:
            result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    else:
        return error(rpc_id, -32601, "Method not found")
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}
