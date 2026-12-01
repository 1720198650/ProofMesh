"""Construct standalone obligations and assemble the same proof terms in dependency order."""

import json
from collections import defaultdict
from dataclasses import dataclass
from textwrap import indent

from .guard import check_lean_source, normalize_sublemma_hygiene, signature_present, visible_source


def import_header(imports):
    return "".join(f"import {name}\n" for name in sorted(set(imports)))


def proposition_term(statement):
    if "\n" in statement or ":=" in statement:
        return "(\n" + indent(statement, "  ") + "\n)"
    return f"({statement})"


def theorem_signature(name, statement, children=()):
    binders = "".join(f" ({c['node_id']} : {proposition_term(c['statement'])})" for c in children)
    # Preserve the contract returned to callers for existing single-line tasks.
    target = proposition_term(statement) if "\n" in statement or ":=" in statement else statement
    return f"theorem {name}{binders} : {target}"


def obligation(name, statement, imports, body, children=(), helpers="", *, node_id=None):
    """Each child must independently denote a Prop before it enters the glue context."""
    source = import_header(imports)
    source += "section\n"
    namespace = f"ProofMesh.Node_{node_id}" if node_id is not None else None
    if namespace:
        source += f"namespace {namespace}\n"
    for child in children:
        source += f"example : Prop := {proposition_term(child['statement'])}\n"
    signature = theorem_signature(name, statement, children)
    if helpers.strip():
        if visible_source(helpers) is None:
            raise ValueError("unbalanced comment in helpers")
        # Elaborate the type before helper names or local instances enter scope.
        domains = [proposition_term(c["statement"]) for c in children]
        contract = " → ".join([*domains, proposition_term(statement)])
        source += f"private abbrev proofMeshFrozenType : Prop := {contract}\n"
        source += "section ProofMeshHelpers\n" + normalize_sublemma_hygiene(helpers) + "\n"
    source += signature + " :=\n" + indent(normalize_sublemma_hygiene(body), "  ") + "\n"
    if helpers.strip():
        # Check the exported theorem in the original scope, after helper-local
        # options, variables and open namespaces have gone out of scope.
        source += f"end ProofMeshHelpers\nexample : proofMeshFrozenType := @{name}\n"
    if namespace:
        source += f"end {namespace}\n"
    source += "end\n"
    return source, signature


@dataclass
class MergeResult:
    ok: bool
    source: str
    errors: list[str]


def merge_task(task, nodes, *, allowed_imports=None):
    nodes = [node for node in nodes if node["status"] != "PRUNED"]
    children = defaultdict(list)
    for node in nodes:
        children[node["parent_node_id"]].append(node)
    roots = children[None]
    if len(roots) != 1:
        return MergeResult(False, "", ["expected a single root"])
    if roots[0]["statement"] != task["frozen_statement"]:
        return MergeResult(False, "", ["root proposition differs from the frozen task statement"])
    output = [import_header(m for n in nodes for m in n["imports"])]
    stack = [(roots[0], False)]
    visited = set()
    while stack:
        node, emit = stack.pop()
        key = node["node_id"]
        deps = children[key]
        if not emit:
            if key in visited:
                return MergeResult(False, "", ["cycle or repeated node"])
            visited.add(key)
            stack.append((node, True))
            stack.extend((child, False) for child in reversed(deps))
            continue
        if deps and node["status"] == "DECOMPOSED" and node["glue_proof"]:
            lines = ["by"]
            for child in deps:
                alias = child["node_id"]
                decl = f"have {alias} : {proposition_term(child['statement'])} := ProofMesh.Node_{alias}.goal"
                lines.append(indent(decl, "  "))
            lines.append("  exact\n" + indent(node["glue_proof"], "    "))
            body = "\n".join(lines)
            helpers = node.get("glue_helpers", "")
        elif not deps and node["status"] == "VERIFIED" and node["verified_body"]:
            body = node["verified_body"]
            helpers = node.get("verified_helpers", "")
        else:
            return MergeResult(False, "", [f"{key} is incomplete"])
        root = node["parent_node_id"] is None
        name = task["module_name"] if root else "goal"
        try:
            theorem, signature = obligation(name, node["statement"], [], body, helpers=helpers,
                                            node_id=None if root else key)
        except ValueError as exc:
            return MergeResult(False, "", [str(exc)])
        if not signature_present(theorem, signature):
            return MergeResult(False, "", [f"{key}: expected exactly one frozen theorem signature"])
        output.append(theorem)
    if len(visited) != len(nodes):
        return MergeResult(False, "", ["unreachable nodes"])
    source = "\n".join(part for part in output if part)
    if allowed_imports is None:
        permitted = task.get("allowed_imports", task.get("imports", ()))
        allowed_imports = set(json.loads(permitted) if isinstance(permitted, str) else permitted)
    result = check_lean_source(source, require_theorem=True, allow_sorry=False, forbid_global_simp=True,
                               allowed_imports=allowed_imports,
                               target_module=task["module_name"])
    return MergeResult(result.ok, source, result.errors)
