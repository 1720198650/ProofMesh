"""Durable blackboard. All state transitions are serialized by SQLite itself."""

import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

FAILURE_CLASSES = (
    "STATEMENT_FALSE", "HYPOTHESIS_WEAK", "MISSING_MATHLIB_LEMMA",
    "TACTIC_TIMEOUT", "OOM_BLOWUP", "LOCAL_STUCK",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, module_name TEXT NOT NULL, frozen_statement TEXT NOT NULL,
    imports TEXT NOT NULL, backend TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ACTIVE',
    merged_source TEXT, merge_error TEXT, allowed_imports TEXT NOT NULL DEFAULT '[]',
    shared_prelude TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS nodes (
    node_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks, parent_node_id TEXT REFERENCES nodes,
    statement TEXT NOT NULL, imports TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN
        ('OPEN','LEASED','DECOMPOSED','VERIFIED','NEEDS_REPLAN','PRUNED')),
    claimed_by TEXT, model_family TEXT, harness TEXT, lease_expires_at REAL,
    lease_epoch INTEGER NOT NULL DEFAULT 0, verified_body TEXT, glue_proof TEXT,
    draft_checkpoint TEXT, contributor TEXT, first_false_family TEXT, first_false_version INTEGER,
    verified_helpers TEXT NOT NULL DEFAULT '', glue_helpers TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT 'unknown', harness_version TEXT NOT NULL DEFAULT 'unknown',
    session_deadline_at REAL, max_verify_attempts INTEGER, verify_attempts_used INTEGER NOT NULL DEFAULT 0,
    token_budget INTEGER, planner_guidance TEXT NOT NULL DEFAULT '', depends_on TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS task_nodes ON nodes(task_id, parent_node_id);
CREATE TABLE IF NOT EXISTS negative_cache (
    id INTEGER PRIMARY KEY, node_id TEXT NOT NULL REFERENCES nodes, version INTEGER NOT NULL,
    failure_class TEXT NOT NULL, strategy_fingerprint TEXT NOT NULL, tried_approach TEXT NOT NULL,
    lean_error_digest TEXT NOT NULL, verifiable_fact TEXT NOT NULL, recommended_action TEXT NOT NULL,
    model_family TEXT NOT NULL, compiler_fact TEXT NOT NULL, compiler_digest TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS cache_lookup ON negative_cache(node_id, version, id DESC);
CREATE TABLE IF NOT EXISTS verifications (
    run_id INTEGER PRIMARY KEY, node_id TEXT NOT NULL REFERENCES nodes, lease_epoch INTEGER NOT NULL,
    tier TEXT NOT NULL, backend TEXT NOT NULL, ok INTEGER NOT NULL, guard_ok INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL, peak_rss_mb REAL, lean_error_digest TEXT NOT NULL,
    verifiable_fact TEXT NOT NULL, compiler_checked INTEGER NOT NULL
);
"""


class ProofMeshDB:
    def __init__(self, path="proofmesh.sqlite3", lease_ttl=None):
        self.lease_ttl = int(os.environ.get("PROOFMESH_LEASE_TTL", 1500) if lease_ttl is None else lease_ttl)
        if self.lease_ttl < 1:
            raise ValueError("lease_ttl must be at least one second")
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        with self.transaction() as conn:
            task_columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "shared_prelude" not in task_columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN shared_prelude TEXT NOT NULL DEFAULT ''")
            if "allowed_imports" not in task_columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN allowed_imports TEXT NOT NULL DEFAULT '[]'")
                conn.execute("UPDATE tasks SET allowed_imports=imports")
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)")}
            for name, definition in (
                ("verified_helpers", "TEXT NOT NULL DEFAULT ''"), ("glue_helpers", "TEXT NOT NULL DEFAULT ''"),
                ("model_id", "TEXT NOT NULL DEFAULT 'unknown'"), ("harness_version", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("depends_on", "TEXT NOT NULL DEFAULT '[]'"), ("session_deadline_at", "REAL"), ("max_verify_attempts", "INTEGER"),
                ("verify_attempts_used", "INTEGER NOT NULL DEFAULT 0"),
                ("token_budget", "INTEGER"), ("planner_guidance", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in columns:
                    conn.execute(f"ALTER TABLE nodes ADD COLUMN {name} {definition}")
            # All ways out of LEASED, including pruning descendants, end the session.
            if "token_budget" not in columns:
                conn.execute("DROP TRIGGER IF EXISTS clear_participant_budget")
            conn.execute("""CREATE TRIGGER IF NOT EXISTS clear_participant_budget
                            AFTER UPDATE OF status ON nodes WHEN NEW.status != 'LEASED'
                            AND (NEW.session_deadline_at IS NOT NULL OR NEW.max_verify_attempts IS NOT NULL
                                 OR NEW.token_budget IS NOT NULL OR NEW.verify_attempts_used != 0)
                            BEGIN UPDATE nodes SET session_deadline_at=NULL, max_verify_attempts=NULL,
                                  token_budget=NULL, verify_attempts_used=0 WHERE node_id=NEW.node_id; END""")

    @contextmanager
    def transaction(self, *, write=True):
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield self.conn
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise

    def reclaim_expired_leases(self, now=None):
        with self.transaction() as conn:
            expired = conn.execute("""
                UPDATE nodes SET status='OPEN', claimed_by=NULL, lease_expires_at=NULL
                WHERE status='LEASED' AND lease_expires_at<=? RETURNING node_id
            """, (time.time() if now is None else now,)).fetchall()
        for row in expired:
            logging.getLogger(__name__).info("reclaimed expired lease %s", row["node_id"])
        return len(expired)

    def close(self):
        with self.lock:
            self.conn.close()
