"""Static checks, local Lean compilation, and opt-in container preflight."""

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .guard import check_lean_source, normalize_sublemma_hygiene

CACHE_ENV = {"LAKE_ARTIFACT_CACHE": "true", "LAKE_RESTORE_ARTIFACTS": "true"}
LEAN_OPTIONS = ["-DmaxHeartbeats=400000", "-DautoImplicit=false"]


@dataclass
class VerifyResult:
    ok: bool
    guard_ok: bool
    errors: list[str]
    lean_error_digest: str
    verifiable_fact: str
    duration_ms: int
    peak_rss_mb: float | None
    backend: str
    compiler_checked: bool


def build_l2_command(source_path, image):
    """The image contains the pinned Lake project and caches at its WORKDIR."""
    return [
        "docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
        "--pids-limit", "128", "--cpus", "6", "--memory", "12g", "--memory-swap", "12g",
        "--ulimit", "fsize=268435456:268435456", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--user", "1000:1000",
        "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m",
        "--env", "LAKE_ARTIFACT_CACHE=true", "--env", "LAKE_RESTORE_ARTIFACTS=true",
        "--mount", f"type=bind,src={Path(source_path).resolve()},dst=/proof.lean,readonly",
        image, "timeout", "--kill-after=10", "900", "lake", "env", "lean", "--threads=6",
        *LEAN_OPTIONS, "/proof.lean",
    ]


def signature_present(source, signature):
    """Ignore line comments and nested block comments when checking the contract."""
    depth = 0
    visible = []
    line_comment = False
    for token in re.split(r"(/-|-/|--|\n)", source):
        if token == "\n":
            visible.append(token)
            line_comment = False
        if token == "\n" or line_comment:
            continue
        if token == "/-":
            depth += 1
            visible.append(" ")
        elif token == "-/" and depth:
            depth -= 1
        elif depth == 0:
            if token == "--":
                line_comment = True
            else:
                visible.append(token)
    declaration = r"^" + re.escape(signature) + r"[ \t]+:=(?=[ \t\n]|$)"
    return depth == 0 and len(re.findall(declaration, "".join(visible), re.M)) == 1


def run_compiler(cmd, *, output, cwd, timeout, local):
    options = dict(cwd=cwd, env={**os.environ, **CACHE_ENV}, stdout=output, stderr=subprocess.STDOUT)
    if not local or not hasattr(os, "wait4"):
        result = subprocess.run(cmd, timeout=timeout, check=False, **options)
        return result.returncode, None

    # wait4 attributes the high-water mark to this child, even during parallel runs.
    deadline = time.monotonic() + timeout
    with subprocess.Popen(cmd, start_new_session=True, **options) as process:
        while True:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                process.returncode = os.waitstatus_to_exitcode(status)
                divisor = 1024 ** 2 if sys.platform == "darwin" else 1024
                return process.returncode, round(usage.ru_maxrss / divisor, 2)
            if time.monotonic() >= deadline:
                os.killpg(process.pid, signal.SIGKILL)
                raise subprocess.TimeoutExpired(cmd, timeout)
            time.sleep(0.02)


class Verifier:
    def __init__(self, backend=None, project_dir=None, l2_image=None):
        self.backend = backend or ("lean" if shutil.which("lake") else "mock")
        if self.backend not in {"lean", "mock"}:
            raise ValueError("backend must be lean or mock")
        self.project_dir = project_dir or os.getenv("PROOFMESH_LEAN_PROJECT")
        self.l2_image = l2_image or os.getenv("PROOFMESH_L2_IMAGE")

    def verify(self, source, expected_signature, *, allow_sorry=False, target_module=None):
        return self._check(source, expected_signature, allow_sorry, target_module, l2=False)

    def preflight(self, source, expected_signature, *, target_module=None):
        return self._check(source, expected_signature, False, target_module, l2=True)

    def _check(self, source, signature, allow_sorry, target_module, l2):
        start = time.monotonic()
        source = source if l2 else normalize_sublemma_hygiene(source)
        guard = check_lean_source(source, allowed_imports=set(), target_module=target_module,
                                  forbid_global_simp=True, allow_sorry=allow_sorry)
        errors = list(guard.errors)
        if guard.ok and not signature_present(source, signature):
            errors.append("expected exactly one frozen theorem signature")
        backend = "docker" if l2 else self.backend
        compiled = False
        peak = None
        if not errors:
            if backend == "mock":
                # A deterministic transport fixture. Recognize the demo's explicit failure.
                if re.search(r"^\s*(?:by\s+)?fail\b", source, re.M):
                    errors.append("mock: explicit failing tactic")
            elif l2 and not self.l2_image:
                errors.append("PROOFMESH_L2_IMAGE is required for Docker preflight")
            else:
                try:
                    errors, compiled, peak = self._compile(source, l2, allow_sorry)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    errors.append(str(exc))
        fact = ""
        if compiled:
            fact = ("Lean rejected the generated source" if errors else
                    "Lean elaborated a draft with placeholders permitted" if allow_sorry else
                    "Lean compiled the frozen theorem")
        return VerifyResult(not errors, guard.ok, errors, " ".join(" ".join(errors).split())[:300],
                            fact, round((time.monotonic() - start) * 1000), peak, backend, compiled)

    def _compile(self, source, l2, allow_sorry):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as output:
            path = Path(tmp, "Proof.lean")
            path.write_text(source, encoding="utf-8")
            if l2:
                # The container runs as an unprivileged user.
                path.chmod(0o644)
                cmd = build_l2_command(path, self.l2_image)
            else:
                cmd = ["lake", "env", "lean", *LEAN_OPTIONS, str(path)]
            code, peak = run_compiler(cmd, output=output, cwd=self.project_dir,
                                      timeout=930 if l2 else 120, local=not l2)
            output.seek(0)
            diagnostic = output.read(4096).decode(errors="replace").strip()
            if code:
                lean_error = code == 1 and bool(re.search(r"\.lean:\d+:\d+: error", diagnostic))
                return [diagnostic or f"compiler process exited with code {code}"], lean_error, peak
            if not allow_sorry:
                output.seek(0)
                if any(b"declaration uses 'sorry'" in line for line in output):
                    return ["compiler reported a placeholder in a strict proof"], True, peak
            return [], True, peak
