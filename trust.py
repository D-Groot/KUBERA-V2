"""
trust.py — KUBERA v2

THE CORE DECISION ENGINE. Contains ZERO LLM calls. Pure Python, pure
arithmetic and if/elif routing. This is the module you point to when a
judge asks "how do I know this isn't just an LLM guessing."

Takes a combined report (built by the orchestrator from ingest.py,
integrity.py, extract.py, contradict.py, and evidence.py outputs) plus a
checklist of required evidence for the applicant's loan type, and returns
exactly one of the 6 evidence states + a trust score + structured reasons.

This module never writes prose. "reasons" and "missing_evidence" are
structured facts (dicts/strings naming what happened) — explain.py is the
only place free text gets generated, and only from facts handed to it.
"""

from __future__ import annotations
from typing import Any


# ---------------------------------------------------------------------------
# Tunable constants — every number that affects the outcome lives here,
# named, so the team (and judges) can see exactly what drives the result.
# ---------------------------------------------------------------------------

# --- trust_score weights (must sum to 1.0) ---
# integrity_score:            are the documents themselves untampered / clear?
# extraction_confidence_avg:  how confident was the LLM extraction step?
# (1 - contradiction_severity): inverse of how bad any contradictions are
# evidence_completeness:      fraction of required documents present
# policy_case_similarity_avg: how well does this case match known good
#                              policy clauses / precedent cases?
WEIGHT_RECENCY = 0.10
# Rebalance existing weights to account for recency without changing sum.
WEIGHT_INTEGRITY = 0.25
WEIGHT_EXTRACTION_CONFIDENCE = 0.18
WEIGHT_CONTRADICTION_INVERSE = 0.22
WEIGHT_COMPLETENESS = 0.17
WEIGHT_POLICY_SIMILARITY = 0.08

assert abs(
    WEIGHT_INTEGRITY + WEIGHT_EXTRACTION_CONFIDENCE + WEIGHT_CONTRADICTION_INVERSE
    + WEIGHT_COMPLETENESS + WEIGHT_POLICY_SIMILARITY + WEIGHT_RECENCY - 1.0
) < 1e-9, "trust_score weights must sum to 1.0"

# --- routing thresholds ---
# Completeness at/above this counts as "full" for routing purposes.
FULL_COMPLETENESS_THRESHOLD = 1.0
# Completeness at/above this (but below full) is "close enough to ask one
# more targeted question" rather than "incomplete" (which implies several
# gaps). Below this, we treat it as properly incomplete.
NEEDS_MORE_INFO_THRESHOLD = 0.75
# If nothing else specifically disqualifies the case, but the overall
# trust score is still below this floor, we refuse to conclude rather
# than rubber-stamp a low-confidence "sufficient".
#
# NOTE on why this is 65, not lower: even a genuinely weak case (poor
# integrity, low extraction confidence, low policy similarity) still
# picks up a big chunk of score just from "no contradiction found" and
# "nothing technically missing" (those two weights alone sum to 0.45).
# A floor below ~65 would let a case with weak documents but no detected
# conflict slide through as "sufficient". Tune this constant alongside
# the weights above if you change either — they interact.
CANNOT_CONCLUDE_FLOOR = 65  # trust_score is on a 0-100 scale

# trust_score is computed on 0-1 internally then scaled to 0-100 for display.
SCORE_SCALE = 100


# ---------------------------------------------------------------------------
# Step 1: evidence completeness
# ---------------------------------------------------------------------------

def compute_evidence_completeness(present_categories: list[str],
                                   required_categories: list[str]) -> float:
    """
    Fraction of the required-evidence checklist that's actually present.
    e.g. required=["income_proof","kyc","address_proof"], present has 2 of
    3 -> 0.667.

    Returns 1.0 if there's nothing required (edge case, avoids div-by-zero).
    """
    if not required_categories:
        return 1.0
    present_set = set(present_categories)
    matched = [c for c in required_categories if c in present_set]
    return len(matched) / len(required_categories)


def compute_missing_evidence(present_categories: list[str],
                              required_categories: list[str]) -> list[str]:
    """Returns the list of required categories that are NOT present."""
    present_set = set(present_categories)
    return [c for c in required_categories if c not in present_set]


# ---------------------------------------------------------------------------
# Step 2: trust score
# ---------------------------------------------------------------------------

def compute_trust_score(
    integrity_score: float,
    extraction_confidence_avg: float,
    contradiction_severity: float,
    evidence_completeness: float,
    policy_case_similarity_avg: float,
    recency_score: float = 0.5,
) -> int:
    """
    Weighted combination of five 0-1 signals into a single 0-100 trust
    score. This is a transparent formula, not a black-box model — every
    input and weight is named above and can be read out loud to a judge.

    Args (all expected to already be normalised to a 0-1 scale):
        integrity_score:             1.0 = clean documents, 0.0 = heavily tampered
        extraction_confidence_avg:   average LLM extraction confidence across fields
        contradiction_severity:      0.0 = no contradictions, 1.0 = severe conflict
        evidence_completeness:       fraction of required docs present
        policy_case_similarity_avg:  average similarity to matched policy/cases

    Returns an integer 0-100.
    """
    # Clamp every input defensively — upstream modules should already
    # produce 0-1 values, but a bad extraction shouldn't be able to push
    # the score out of range and skew the router.
    def clamp(x: float) -> float:
        return max(0.0, min(1.0, x))

    integrity_score = clamp(integrity_score)
    extraction_confidence_avg = clamp(extraction_confidence_avg)
    contradiction_severity = clamp(contradiction_severity)
    evidence_completeness = clamp(evidence_completeness)
    policy_case_similarity_avg = clamp(policy_case_similarity_avg)
    recency_score = clamp(recency_score)

    raw_score = (
        WEIGHT_INTEGRITY * integrity_score
        + WEIGHT_EXTRACTION_CONFIDENCE * extraction_confidence_avg
        + WEIGHT_CONTRADICTION_INVERSE * (1 - contradiction_severity)
        + WEIGHT_COMPLETENESS * evidence_completeness
        + WEIGHT_POLICY_SIMILARITY * policy_case_similarity_avg
        + WEIGHT_RECENCY * recency_score
    )

    return round(raw_score * SCORE_SCALE)


# ---------------------------------------------------------------------------
# Step 3: the router — this is the "no LLM decides anything" proof
# ---------------------------------------------------------------------------

def route_evidence_state(
    missing_evidence: list[str],
    has_contradiction_flag: bool,
    has_integrity_flag: bool,
    evidence_completeness: float,
    trust_score: int,
) -> str:
    """
    Pure if/elif routing to exactly one of the 6 evidence states.
    Priority order matters: a hard contradiction always wins over an
    otherwise-decent score, and missing mandatory documents always wins
    over everything else (you can't assess evidence you don't have).

    This function is intentionally boring and readable — that's the point.
    """
    if missing_evidence:
        return "incomplete"

    if has_contradiction_flag:
        return "conflicting"

    if has_integrity_flag:
        return "questionable_quality"

    if evidence_completeness < FULL_COMPLETENESS_THRESHOLD:
        # We already know nothing is *missing* (checked above), so a
        # completeness below 1.0 here means "everything required is
        # technically present, but something's thin/borderline" — ask
        # one more targeted question rather than a blanket "incomplete".
        if evidence_completeness >= NEEDS_MORE_INFO_THRESHOLD:
            return "needs_more_info"
        else:
            return "incomplete"

    if trust_score < CANNOT_CONCLUDE_FLOOR:
        # Nothing specific tripped, but the overall picture still isn't
        # trustworthy enough to say "sufficient". Refuse rather than guess.
        return "cannot_conclude"

    return "sufficient"


# ---------------------------------------------------------------------------
# Step 4: top-level entry point
# ---------------------------------------------------------------------------

def assess_trust(report: dict[str, Any], required_categories: list[str]) -> dict[str, Any]:
    """
    Main function the orchestrator calls.

    Expected shape of `report` (built upstream from ingest/integrity/
    extract/contradict/evidence outputs):
    {
        "present_categories": ["income_proof", "kyc"],
        "integrity_score": 0.95,               # 1.0 = clean
        "extraction_confidence_avg": 0.9,
        "contradictions": [...],               # from contradict.py
        "integrity_flags": [...],               # e.g. ["tampered_image"]
        "policy_case_similarity_avg": 0.7,
    }

    Returns:
    {
        "evidence_state": one of the 6 states,
        "trust_score": int 0-100,
        "reasons": [structured fact strings/dicts],
        "missing_evidence": [category, ...],
    }
    """
    present_categories = report.get("present_categories", [])
    contradictions = report.get("contradictions", [])
    integrity_flags = report.get("integrity_flags", [])

    evidence_completeness = compute_evidence_completeness(present_categories, required_categories)
    missing_evidence = compute_missing_evidence(present_categories, required_categories)

    # contradiction_severity: turn the list of contradiction dicts into a
    # single 0-1 severity number. "high" severity contradictions dominate;
    # this is intentionally simple and easy to explain out loud.
    if any(c.get("severity") == "high" for c in contradictions):
        contradiction_severity = 1.0
    elif any(c.get("severity") == "medium" for c in contradictions):
        contradiction_severity = 0.5
    else:
        contradiction_severity = 0.0

    trust_score = compute_trust_score(
        integrity_score=report.get("integrity_score", 1.0),
        extraction_confidence_avg=report.get("extraction_confidence_avg", 1.0),
        contradiction_severity=contradiction_severity,
        evidence_completeness=evidence_completeness,
        policy_case_similarity_avg=report.get("policy_case_similarity_avg", 0.0),
        recency_score=report.get("recency_score", 0.5),
    )

    evidence_state = route_evidence_state(
        missing_evidence=missing_evidence,
        has_contradiction_flag=len(contradictions) > 0,
        has_integrity_flag=len(integrity_flags) > 0,
        evidence_completeness=evidence_completeness,
        trust_score=trust_score,
    )

    # Structured reasons — plain facts, not prose. explain.py turns these
    # into human-readable sentences later; we never write sentences here.
    reasons: list[dict[str, Any]] = []
    if missing_evidence:
        reasons.append({"type": "missing_evidence", "categories": missing_evidence})
    for c in contradictions:
        reasons.append({"type": "contradiction", "detail": c})
    for flag in integrity_flags:
        reasons.append({"type": "integrity_flag", "detail": flag})
    reasons.append({"type": "evidence_completeness", "value": round(evidence_completeness, 3)})
    reasons.append({"type": "trust_score", "value": trust_score})
    reasons.append({"type": "recency_score", "value": round(report.get("recency_score", 0.5), 3)})

    return {
        "evidence_state": evidence_state,
        "trust_score": trust_score,
        "reasons": reasons,
        "missing_evidence": missing_evidence,
    }


# ---------------------------------------------------------------------------
# __main__ test block — 3 cases matching the 3 demo scenarios.
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import json

    required = ["income_proof", "kyc", "address_proof", "bank_statement_3mo"]

    print("=== Scenario 1: Clean approval -> expect 'sufficient' ===")
    clean_report = {
        "present_categories": ["income_proof", "kyc", "address_proof", "bank_statement_3mo"],
        "integrity_score": 0.98,
        "extraction_confidence_avg": 0.93,
        "contradictions": [],
        "integrity_flags": [],
        "policy_case_similarity_avg": 0.85,
    }
    result_1 = assess_trust(clean_report, required)
    print(json.dumps(result_1, indent=2))
    assert result_1["evidence_state"] == "sufficient", \
        f"Expected sufficient, got {result_1['evidence_state']}"

    print("\n=== Scenario 2: Contradiction catch -> expect 'conflicting' ===")
    conflict_report = {
        "present_categories": ["income_proof", "kyc", "address_proof", "bank_statement_3mo"],
        "integrity_score": 0.95,
        "extraction_confidence_avg": 0.9,
        "contradictions": [
            {
                "field": "monthly_income", "source_a": "doc_001", "value_a": 70000,
                "source_b": "doc_002", "value_b": 45000, "severity": "high",
                "method": "income_variance",
            }
        ],
        "integrity_flags": [],
        "policy_case_similarity_avg": 0.6,
    }
    result_2 = assess_trust(conflict_report, required)
    print(json.dumps(result_2, indent=2))
    assert result_2["evidence_state"] == "conflicting", \
        f"Expected conflicting, got {result_2['evidence_state']}"

    print("\n=== Scenario 3: Honest refusal (missing KYC + thin evidence) -> expect 'incomplete' ===")
    thin_report = {
        "present_categories": ["income_proof"],  # missing kyc, address_proof, bank_statement_3mo
        "integrity_score": 0.7,
        "extraction_confidence_avg": 0.6,
        "contradictions": [],
        "integrity_flags": [],
        "policy_case_similarity_avg": 0.3,
    }
    result_3 = assess_trust(thin_report, required)
    print(json.dumps(result_3, indent=2))
    assert result_3["evidence_state"] == "incomplete", \
        f"Expected incomplete, got {result_3['evidence_state']}"
    assert set(result_3["missing_evidence"]) == {"kyc", "address_proof", "bank_statement_3mo"}

    print("\n=== Bonus scenario 4: nothing missing, no contradiction, but score too low -> expect 'cannot_conclude' ===")
    low_confidence_report = {
        "present_categories": ["income_proof", "kyc", "address_proof", "bank_statement_3mo"],
        "integrity_score": 0.3,               # poor quality scans
        "extraction_confidence_avg": 0.35,    # LLM wasn't confident either
        "contradictions": [],
        "integrity_flags": [],                # no hard tamper flag, just generally weak
        "policy_case_similarity_avg": 0.2,
    }
    result_4 = assess_trust(low_confidence_report, required)
    print(json.dumps(result_4, indent=2))
    assert result_4["evidence_state"] == "cannot_conclude", \
        f"Expected cannot_conclude, got {result_4['evidence_state']}"

    print("\nAll assertions passed.")
