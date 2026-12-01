"""Construct standalone obligations and assemble the same proof terms in dependency order."""

from collections import defaultdict
from dataclasses import dataclass
from textwrap import indent

from .guard import check_lean_source, normalize_sublemma_hygiene


def import_header(imports):
    return "".join(f"import {name}\n" for name in sorted(set(imports)))


def obligation(name, statement, imports, body, children=()):
    """Each child must independently denote a Prop before it enters the glue context."""
    source = import_header(imports)
    for child in children:
        source += f"example : Prop := ({child['statement']})\n"
    binders = "".join(f" ({c['node_id']} : ({c['statement']}))" for c in children)
    signature = f"theorem {name}{binders} : {statement}"
    source += signature + " :=\n" + indent(normalize_sublemma_hygiene(body), "  ") + "\n"
    return source, signature


@dataclass
class MergeResult:
    ok: bool
    source: str
    errors: list[str]


def merge_task(task, nodes):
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
                lines.append(f"  have {alias} : ({child['statement']}) := ProofMesh.Node_{alias}.goal")
            lines.append("  exact\n" + indent(node["glue_proof"], "    "))
            body = "\n".join(lines)
        elif not deps and node["status"] == "VERIFIED" and node["verified_body"]:
            body = node["verified_body"]
        else:
            return MergeResult(False, "", [f"{key} is incomplete"])
        root = node["parent_node_id"] is None
        name = task["module_name"] if root else "goal"
        theorem, _ = obligation(name, node["statement"], [], body)
        if root:
            output.append(theorem)
        else:
            ns = f"ProofMesh.Node_{key}"
            output.append(f"section\nnamespace {ns}\n{theorem}end {ns}\nend\n")
    if len(visited) != len(nodes):
        return MergeResult(False, "", ["unreachable nodes"])
    source = "\n".join(part for part in output if part)
    result = check_lean_source(source, require_theorem=True, allow_sorry=False, forbid_global_simp=True,
                               allowed_imports=set(), target_module=task["module_name"])
    return MergeResult(result.ok, source, result.errors)
