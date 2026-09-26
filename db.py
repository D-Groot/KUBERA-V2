"""
db.py — SQLite storage layer for KUBERA v2.

One file, five tables, plain sqlite3 (no ORM — easier to read and debug
live in front of judges than SQLAlchemy models).

Tables:
    cases            one row per loan application
    documents        one row per uploaded file, plus its raw text + integrity result
    extracted_claims one row per (field, value) pulled out of a document
    decisions        one row per case — the final §4.4 payload, kept in sync
    audit_log        append-only trail of every pipeline step (never overwritten)

Everything else in the codebase (app_core.py) should go through the
functions below rather than writing raw SQL — that keeps the schema in
one place if we need to change it under time pressure.
"""

import sqlite3
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).parent / "kubera.db"


def _now() -> str:
    """ISO-8601 UTC timestamp string, used everywhere we need 'when'."""
    return datetime.now(timezone.utc).isoformat()


def get_connection() -> sqlite3.Connection:
    """
    One connection per call — SQLite + Streamlit's rerun model don't mix
    well with a single long-lived connection shared across reruns, and
    connecting is cheap enough for a demo-scale app.
    """
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # lets us read rows like dicts (row["field"])
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create all tables if they don't exist yet. Safe to call every app start."""
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS cases (
            case_id     TEXT PRIMARY KEY,
            loan_type   TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'created',
            created_at  TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            doc_id            TEXT PRIMARY KEY,
            case_id           TEXT NOT NULL,
            doc_type          TEXT NOT NULL,
            filename          TEXT NOT NULL,
            file_path         TEXT NOT NULL,
            raw_text          TEXT,
            extraction_method TEXT,
            integrity_result  TEXT,   -- JSON blob: {"is_tampered": bool, "issues": [...]}
            created_at        TEXT NOT NULL,
            FOREIGN KEY (case_id) REFERENCES cases(case_id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS extracted_claims (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id      TEXT NOT NULL,
            case_id     TEXT NOT NULL,
            field       TEXT NOT NULL,
            value       TEXT,        -- stored as text, caller casts as needed
            unit        TEXT,
            confidence  REAL,
            created_at  TEXT NOT NULL,
            FOREIGN KEY (doc_id) REFERENCES documents(doc_id),
            FOREIGN KEY (case_id) REFERENCES cases(case_id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS decisions (
            case_id           TEXT PRIMARY KEY,
            evidence_state    TEXT NOT NULL,
            trust_score       INTEGER NOT NULL,
            recommendation    TEXT NOT NULL,
            explanation       TEXT,
            citations         TEXT,   -- JSON list
            missing_evidence  TEXT,   -- JSON list
            updated_at        TEXT NOT NULL,
            FOREIGN KEY (case_id) REFERENCES cases(case_id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id     TEXT NOT NULL,
            step        TEXT NOT NULL,
            result      TEXT NOT NULL,
            detail      TEXT,
            timestamp   TEXT NOT NULL,
            FOREIGN KEY (case_id) REFERENCES cases(case_id)
        )
    """)

    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# cases
# ---------------------------------------------------------------------------

def insert_case(loan_type: str) -> str:
    case_id = f"case_{uuid.uuid4().hex[:8]}"
    conn = get_connection()
    conn.execute(
        "INSERT INTO cases (case_id, loan_type, status, created_at) VALUES (?, ?, ?, ?)",
        (case_id, loan_type, "created", _now()),
    )
    conn.commit()
    conn.close()
    return case_id


def get_case(case_id: str) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_cases() -> list[dict]:
    conn = get_connection()
    rows = conn.execute("SELECT * FROM cases ORDER BY created_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_case_status(case_id: str, status: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE cases SET status = ? WHERE case_id = ?", (status, case_id))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# documents
# ---------------------------------------------------------------------------

def insert_document(
    case_id: str,
    doc_type: str,
    filename: str,
    file_path: str,
    raw_text: str = "",
    extraction_method: str = "",
    integrity_result: Optional[dict] = None,
) -> str:
    doc_id = f"doc_{uuid.uuid4().hex[:8]}"
    conn = get_connection()
    conn.execute(
        """INSERT INTO documents
           (doc_id, case_id, doc_type, filename, file_path, raw_text,
            extraction_method, integrity_result, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            doc_id, case_id, doc_type, filename, file_path, raw_text,
            extraction_method, json.dumps(integrity_result or {}), _now(),
        ),
    )
    conn.commit()
    conn.close()
    return doc_id


def get_documents(case_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM documents WHERE case_id = ? ORDER BY created_at", (case_id,)
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["integrity_result"] = json.loads(d["integrity_result"] or "{}")
        out.append(d)
    return out


# ---------------------------------------------------------------------------
# extracted_claims
# ---------------------------------------------------------------------------

def insert_claim(case_id: str, doc_id: str, field: str, value, unit: str = "", confidence: float = 0.0) -> None:
    conn = get_connection()
    conn.execute(
        """INSERT INTO extracted_claims (doc_id, case_id, field, value, unit, confidence, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (doc_id, case_id, field, str(value), unit, confidence, _now()),
    )
    conn.commit()
    conn.close()


def get_claims(case_id: str, doc_id: Optional[str] = None) -> list[dict]:
    conn = get_connection()
    if doc_id:
        rows = conn.execute(
            "SELECT * FROM extracted_claims WHERE case_id = ? AND doc_id = ?", (case_id, doc_id)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM extracted_claims WHERE case_id = ?", (case_id,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_claims_for_document(case_id: str, doc_id: str) -> None:
    """Replace a document's prior extraction on re-analysis, scoped to its case."""
    conn = get_connection()
    conn.execute("DELETE FROM extracted_claims WHERE case_id = ? AND doc_id = ?", (case_id, doc_id))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# decisions  (one row per case — upsert, since we re-run assessment/decision
# as new documents arrive)
# ---------------------------------------------------------------------------

def upsert_decision(
    case_id: str,
    evidence_state: str,
    trust_score: int,
    recommendation: str,
    explanation: str,
    citations: list,
    missing_evidence: list,
) -> None:
    conn = get_connection()
    conn.execute(
        """INSERT INTO decisions
               (case_id, evidence_state, trust_score, recommendation,
                explanation, citations, missing_evidence, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(case_id) DO UPDATE SET
               evidence_state = excluded.evidence_state,
               trust_score = excluded.trust_score,
               recommendation = excluded.recommendation,
               explanation = excluded.explanation,
               citations = excluded.citations,
               missing_evidence = excluded.missing_evidence,
               updated_at = excluded.updated_at""",
        (
            case_id, evidence_state, trust_score, recommendation, explanation,
            json.dumps(citations), json.dumps(missing_evidence), _now(),
        ),
    )
    conn.commit()
    conn.close()


def get_decision_row(case_id: str) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM decisions WHERE case_id = ?", (case_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d["citations"] = json.loads(d["citations"] or "[]")
    d["missing_evidence"] = json.loads(d["missing_evidence"] or "[]")
    return d


# ---------------------------------------------------------------------------
# audit_log  (append-only — never update or delete a row, that would defeat
# the point of an audit trail)
# ---------------------------------------------------------------------------

def insert_audit_log(case_id: str, step: str, result: str, detail: str = "") -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO audit_log (case_id, step, result, detail, timestamp) VALUES (?, ?, ?, ?, ?)",
        (case_id, step, result, detail, _now()),
    )
    conn.commit()
    conn.close()


def get_audit_trail(case_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT step, result, detail, timestamp FROM audit_log WHERE case_id = ? ORDER BY id",
        (case_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    # Quick smoke test: build the DB file and print the schema back out.
    init_db()
    print(f"DB initialised at {DB_PATH}")
    conn = get_connection()
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    conn.close()
    print("Tables:", [t["name"] for t in tables])
