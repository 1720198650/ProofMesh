import pytest

from proofmesh.guard import MAX_PROOF_BYTES, check_lean_source, normalize_sublemma_hygiene

GOAL = "theorem goal : True := by trivial"


@pytest.mark.parametrize("token", [
    "sorry", "admit", "axiom", "opaque", "unsafe", "partial", "native_decide", "bv_decide",
    "Lean", "System", "IO", "macro", "attribute", "#check", "set_option pp.all true",
    "a%b", '"quoted"', "«x»", "_root_", "@[inline]", "\u202e", "\0",
])
@pytest.mark.parametrize("prefix", ["", "-- "])
def test_forbidden_even_in_comments(token, prefix):
    assert not check_lean_source(f"{GOAL}\n{prefix}{token}").ok


def test_namespace_local_simp_heartbeat():
    source = f"import Mathlib\nsection\nnamespace Demo\nset_option maxHeartbeats 400000 in\n@[local simp] {GOAL}\nend Demo\nend"
    result = check_lean_source(source, forbid_global_simp=True)
    assert result.ok and result.imports == ["Mathlib"] and result.theorem_count == 1


def test_normalize_and_draft_mode():
    source = f"@[simp] {GOAL}\n-- @[local simp]"
    assert not check_lean_source(source, forbid_global_simp=True).ok
    normalized = normalize_sublemma_hygiene(source)
    assert normalized.count("@[local simp]") == 2
    assert normalize_sublemma_hygiene(normalized) == normalized
    assert check_lean_source(normalized, forbid_global_simp=True).ok
    assert check_lean_source("theorem goal : False := by sorry", allow_sorry=True).ok
    assert not check_lean_source("theorem goal : False := by admit", allow_sorry=True).ok


@pytest.mark.parametrize("tail", ["import Mathlib", "-- do not import here", "/- import -/"])
def test_body_import_rejected(tail):
    assert not check_lean_source(f"import Mathlib\n{GOAL}\n{tail}").ok


def test_import_limits_and_self_reference():
    header = "".join(f"import Conjectures.Demo.T{i}\n" for i in range(17))
    assert not check_lean_source(header + GOAL).ok
    assert not check_lean_source("import Secret.Module\n" + GOAL, allowed_imports=set()).ok
    assert not check_lean_source("import Conjectures.Demo.A\n" + GOAL, allowed_imports=set(),
                                 target_module="Conjectures.Demo.A").ok


def test_size_and_required_declaration():
    for source in ("", "-- comment only", GOAL + " " * MAX_PROOF_BYTES):
        assert not check_lean_source(source).ok
