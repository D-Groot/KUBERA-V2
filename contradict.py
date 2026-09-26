"""
contradict.py — KUBERA v2

Pure deterministic cross-checking, NO LLM calls. Takes the claims
already extracted (by extract.py) across every document in a case and
looks for two kinds of contradiction:

  1. Identity mismatch — does the applicant's name on document A match
     the name on document B? (RapidFuzz normalized similarity.)
  2. Income mismatch — does the salary claimed on a payslip roughly
     match what's actually landing in the bank account? (mean/keyword
     filter over bank_statement credit-like claims + simple variance
     check against the payslip figure.)

Both checks return structured contradiction dicts (field, source_a,
value_a, source_b, value_b, severity, method) — explain.py turns these
into prose later, never this module.
"""

from __future__ import annotations
from typing import Any
import re

from rapidfuzz import fuzz

# ---------------------------------------------------------------------------
# Tunable constants
# ---------------------------------------------------------------------------

NAME_SIMILARITY_THRESHOLD = 0.90   # below this normalized similarity -> identity_mismatch
INCOME_HIGH_SEVERITY_PCT = 0.25    # >25% variance between claimed and observed income -> "high"
INCOME_MEDIUM_SEVERITY_PCT = 0.10  # >10% (but <=25%) -> "medium", matches RBI-FPC-6.1's 10% flag line

# Fields we treat as "the applicant's name" wherever they show up, so we
# can compare across documents that use different field names for the
# same concept (payslip's applicant_name vs property doc's owner_name).
NAME_FIELD_ALIASES = {"applicant_name", "owner_name"}

# Fields we treat as "a monthly income figure" per document type.
INCOME_FIELD_ALIASES = {"net_salary", "average_monthly_credit"}


# ---------------------------------------------------------------------------
# 1b. Date-of-birth matching — same identity-consistency idea as names,
# but on the KYC-specific DOB field, which name-fuzzing can't catch (two
# genuinely different people can share a name; they can't share a DOB).
# ---------------------------------------------------------------------------

def _normalize_date_str(value: str) -> str:
    """Keeps only digits so '31/03/1990', '31-03-1990', and '1990-03-31'
    all reduce to a comparable digit sequence regardless of separator or
    field order noise from OCR."""
    return re.sub(r"\D", "", value or "")


def check_dob_contradictions(claims_by_doc: list[dict[str, Any]]) -> list[dict[str, Any]]:
    contradictions = []
    dob_entries = []
    for doc in claims_by_doc:
        for claim in doc.get("claims", []):
            if claim["field"] == "date_of_birth" and claim.get("value"):
                dob_entries.append((doc.get("doc_type", "document"), str(claim["value"])))

    for i in range(len(dob_entries)):
        for j in range(i + 1, len(dob_entries)):
            type_a, dob_a = dob_entries[i]
            type_b, dob_b = dob_entries[j]
            norm_a, norm_b = _normalize_date_str(dob_a), _normalize_date_str(dob_b)
            if norm_a and norm_b and norm_a != norm_b:
                contradictions.append({
                    "type": "dob_mismatch",
                    "field": "date_of_birth",
                    "source_a": type_a, "value_a": dob_a,
                    "source_b": type_b, "value_b": dob_b,
                    "severity": "high",
                    "method": "exact_digit_comparison",
                })
    return contradictions


# ---------------------------------------------------------------------------
# 1c. ID-number matching — two KYC-type documents claiming to be the same
# applicant should carry the same last-4 ID digits; a mismatch here is a
# stronger identity signal than a fuzzy name match and worth surfacing
# separately with its own severity.
# ---------------------------------------------------------------------------

def check_id_number_contradictions(claims_by_doc: list[dict[str, Any]]) -> list[dict[str, Any]]:
    contradictions = []
    id_entries = []
    for doc in claims_by_doc:
        for claim in doc.get("claims", []):
            if claim["field"] == "id_number_last4" and claim.get("value"):
                id_entries.append((doc.get("doc_type", "document"), str(claim["value"])))

    for i in range(len(id_entries)):
        for j in range(i + 1, len(id_entries)):
            type_a, id_a = id_entries[i]
            type_b, id_b = id_entries[j]
            if id_a != id_b:
                contradictions.append({
                    "type": "id_number_mismatch",
                    "field": "id_number_last4",
                    "source_a": type_a, "value_a": id_a,
                    "source_b": type_b, "value_b": id_b,
                    "severity": "medium",
                    "method": "exact_match",
                })
    return contradictions


# ---------------------------------------------------------------------------
# 1. Name matching
# ---------------------------------------------------------------------------

def compute_name_similarity(name_a: str, name_b: str) -> float:
    """
    RapidFuzz token_sort_ratio handles word-order differences ("Sharma
    Priya" vs "Priya Sharma") and minor OCR noise better than plain
    Levenshtein. Returned on a 0-1 scale (RapidFuzz's native scale is
    0-100) so it's directly comparable to every other 0-1 score in the
    system.
    """
    if not name_a or not name_b:
        return 1.0  # nothing to compare -> don't manufacture a mismatch
    return fuzz.token_sort_ratio(name_a.strip().lower(), name_b.strip().lower()) / 100.0


def check_name_contradictions(claims_by_doc: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Compares every pair of documents that each carry a name-like claim.
    Returns a list of contradiction dicts for any pair below the
    similarity threshold.
    """
    contradictions = []
    named_docs = []
    for doc in claims_by_doc:
        for claim in doc.get("claims", []):
            if claim["field"] in NAME_FIELD_ALIASES:
                named_docs.append((doc["doc_id"], doc.get("doc_type", "document"), claim["field"], str(claim["value"])))

    for i in range(len(named_docs)):
        for j in range(i + 1, len(named_docs)):
            doc_id_a, type_a, field_a, name_a = named_docs[i]
            doc_id_b, type_b, field_b, name_b = named_docs[j]
            similarity = compute_name_similarity(name_a, name_b)
            if similarity < NAME_SIMILARITY_THRESHOLD:
                contradictions.append({
                    "type": "identity_mismatch",
                    "field": "applicant_name",
                    "source_a": type_a, "value_a": name_a,
                    "source_b": type_b, "value_b": name_b,
                    "similarity": round(similarity, 3),
                    "severity": "high" if similarity < 0.7 else "medium",
                    "method": "rapidfuzz_token_sort_ratio",
                })
    return contradictions


# ---------------------------------------------------------------------------
# 2. Income cross-check
# ---------------------------------------------------------------------------

def _percent_variance(claimed: float, observed: float) -> float:
    if claimed == 0:
        return 0.0
    return abs(claimed - observed) / claimed


def check_income_contradictions(claims_by_doc: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Compares a payslip's net_salary claim against a bank statement's
    average_monthly_credit claim. A large gap between what's claimed and
    what's actually observed hitting the account is exactly the pattern
    RBI-FPC-6.1 flags (>10% divergence -> manual review).
    """
    contradictions = []

    payslip_income = None
    payslip_doc_type = None
    bank_income = None
    bank_doc_type = None

    for doc in claims_by_doc:
        for claim in doc.get("claims", []):
            if claim["field"] == "net_salary" and payslip_income is None:
                try:
                    payslip_income = float(claim["value"])
                    payslip_doc_type = doc.get("doc_type", "payslip")
                except (TypeError, ValueError):
                    pass
            if claim["field"] == "average_monthly_credit" and bank_income is None:
                try:
                    bank_income = float(claim["value"])
                    bank_doc_type = doc.get("doc_type", "bank_statement")
                except (TypeError, ValueError):
                    pass

    if payslip_income is None or bank_income is None:
        return contradictions  # can't cross-check what we don't have both sides of

    variance = _percent_variance(payslip_income, bank_income)

    if variance > INCOME_HIGH_SEVERITY_PCT:
        severity = "high"
    elif variance > INCOME_MEDIUM_SEVERITY_PCT:
        severity = "medium"
    else:
        severity = None  # within tolerance, not a contradiction

    if severity:
        contradictions.append({
            "type": "income_conflict",
            "field": "monthly_income",
            "source_a": payslip_doc_type, "value_a": payslip_income,
            "source_b": bank_doc_type, "value_b": bank_income,
            "variance_pct": round(variance * 100, 1),
            "severity": severity,
            "method": "income_variance",
        })

    return contradictions


# ---------------------------------------------------------------------------
# Evidence coverage summary — a light convenience the orchestrator can
# use, not itself a contradiction check.
# ---------------------------------------------------------------------------

def _build_evidence_coverage(claims_by_doc: list[dict[str, Any]]) -> dict[str, int]:
    coverage: dict[str, int] = {}
    for doc in claims_by_doc:
        doc_type = doc.get("doc_type", "unknown")
        coverage[doc_type] = coverage.get(doc_type, 0) + len(doc.get("claims", []))
    return coverage


# ---------------------------------------------------------------------------
# Top-level entry point
# ---------------------------------------------------------------------------

def check_contradictions(case_id: str, claims_by_doc: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Runs every deterministic cross-check over one case's full claim set.

    Args:
        claims_by_doc: [{"doc_id", "doc_type", "claims": [{"field","value",...}]}, ...]

    Returns: {"case_id", "contradictions": [...], "evidence_coverage": {...}}
    """
    contradictions = []
    contradictions.extend(check_name_contradictions(claims_by_doc))
    contradictions.extend(check_income_contradictions(claims_by_doc))
    contradictions.extend(check_dob_contradictions(claims_by_doc))
    contradictions.extend(check_id_number_contradictions(claims_by_doc))

    return {
        "case_id": case_id,
        "contradictions": contradictions,
        "evidence_coverage": _build_evidence_coverage(claims_by_doc),
    }


# ---------------------------------------------------------------------------
# __main__ test block — two conflicting sample values
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import json

    print("=== Test 1: conflicting income + matching name -> expect 1 income_conflict ===")
    claims_case_1 = [
        {
            "doc_id": "doc_001", "doc_type": "payslip",
            "claims": [
                {"field": "applicant_name", "value": "Priya Sharma", "unit": "", "confidence": 0.9},
                {"field": "net_salary", "value": 70000, "unit": "INR", "confidence": 0.9},
            ],
        },
        {
            "doc_id": "doc_002", "doc_type": "bank_statement",
            "claims": [
                {"field": "applicant_name", "value": "Priya Sharma", "unit": "", "confidence": 0.9},
                {"field": "average_monthly_credit", "value": 45000, "unit": "INR", "confidence": 0.85},
            ],
        },
    ]
    result_1 = check_contradictions("case_test01", claims_case_1)
    print(json.dumps(result_1, indent=2))
    assert len(result_1["contradictions"]) == 1
    assert result_1["contradictions"][0]["type"] == "income_conflict"
    assert result_1["contradictions"][0]["severity"] == "high"

    print("\n=== Test 2: mismatched identity -> expect identity_mismatch ===")
    claims_case_2 = [
        {
            "doc_id": "doc_003", "doc_type": "payslip",
            "claims": [{"field": "applicant_name", "value": "Rohan Verma", "unit": "", "confidence": 0.9}],
        },
        {
            "doc_id": "doc_004", "doc_type": "kyc",
            "claims": [{"field": "applicant_name", "value": "Rohit Mehra", "unit": "", "confidence": 0.9}],
        },
    ]
    result_2 = check_contradictions("case_test02", claims_case_2)
    print(json.dumps(result_2, indent=2))
    assert any(c["type"] == "identity_mismatch" for c in result_2["contradictions"])

    print("\n=== Test 3: clean case, no contradictions ===")
    claims_case_3 = [
        {
            "doc_id": "doc_005", "doc_type": "payslip",
            "claims": [
                {"field": "applicant_name", "value": "Ananya Gupta", "unit": "", "confidence": 0.9},
                {"field": "net_salary", "value": 60000, "unit": "INR", "confidence": 0.9},
            ],
        },
        {
            "doc_id": "doc_006", "doc_type": "bank_statement",
            "claims": [
                {"field": "applicant_name", "value": "Ananya Gupta", "unit": "", "confidence": 0.9},
                {"field": "average_monthly_credit", "value": 58500, "unit": "INR", "confidence": 0.85},
            ],
        },
    ]
    result_3 = check_contradictions("case_test03", claims_case_3)
    print(json.dumps(result_3, indent=2))
    assert result_3["contradictions"] == []

    print("\nAll assertions passed.")
