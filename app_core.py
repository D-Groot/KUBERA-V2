"""
app_core.py — orchestration layer for KUBERA v2.

Streamlit calls these functions directly, in this order (SPEC.md §4.5):

    create_case(loan_type)                -> case_id
    add_document(case_id, file_path, doc_type)
    run_extraction(case_id)
    run_assessment(case_id)
    get_decision(case_id)
    escalate_case(case_id)                -> None
    get_audit_trail(case_id)              -> list

Every step is logged to audit_log as it happens, and every step is
wrapped so a module failure degrades the case (to "incomplete" /
"pending") instead of throwing — this runs live in front of judges and
must never crash the UI. GOLDEN RULE reminder: this file never assigns
an evidence_state itself — that decision is made entirely inside
evidence.classify_evidence(), which is pure deterministic code.
"""

import db
import ingest
import extract
import contradict
import evidence
import trust
import explain
from datetime import datetime, timezone

# §11 — which documents are required per loan type. Only home_loan and
# personal_loan are "fully built" per the spec; the rest are working
# config entries proving the engine generalises.
LOAN_REQUIREMENTS = {
    "home_loan": ["income_proof", "kyc", "address_proof", "property_documents", "bank_statement_6mo"],
    "vehicle_loan": ["income_proof", "kyc", "vehicle_quotation", "bank_statement_3mo"],
    "gold_loan": ["kyc", "gold_valuation_certificate"],
    "personal_loan": ["income_proof", "kyc", "bank_statement_3mo"],
    "business_loan": ["income_proof", "kyc", "business_registration", "bank_statement_12mo", "gst_returns"],
}

# doc_type values the UI can tag a file with map onto the "required
# evidence" categories above. Extend this as more doc types are added.
DOC_TYPE_TO_REQUIREMENT = {
    "payslip": "income_proof",
    "salary_slip": "income_proof",
    "kyc": "kyc",
    "id_proof": "kyc",
    "aadhaar": "kyc",
    "pan_card": "kyc",
    "utility_bill": "address_proof",
    "property_papers": "property_documents",
    "bank_statement": "bank_statement",  # loan-specific duration is resolved below
    "bank_statement_3mo": "bank_statement_3mo",
    "bank_statement_6mo": "bank_statement_6mo",
    "bank_statement_12mo": "bank_statement_12mo",
    "vehicle_quote": "vehicle_quotation",
    "gold_certificate": "gold_valuation_certificate",
    "business_reg": "business_registration",
    "gst_return": "gst_returns",
}


def create_case(loan_type: str) -> str:
    """Creates a new case row and returns its case_id."""
    if loan_type not in LOAN_REQUIREMENTS:
        # Don't crash on an unknown loan type — fall back to the loosest
        # config (personal_loan) and record why, so the case still runs.
        db_loan_type = "personal_loan"
    else:
        db_loan_type = loan_type

    case_id = db.insert_case(db_loan_type)
    db.insert_audit_log(case_id, "create_case", "ok", f"loan_type={db_loan_type}")
    return case_id


def add_document(case_id: str, file_path: str, doc_type: str) -> dict:
    """
    Runs ingestion (text/OCR extraction, which already includes gated
    integrity checks for images/scanned PDFs — see ingest.py) on one
    file, saves the document row, logs both steps.

    Returns a small status dict — never raises. If ingestion fails, the
    document is still saved (with empty text noted) so later stages can
    report "incomplete" instead of the whole case silently vanishing.
    """
    import os
    filename = os.path.basename(file_path)

    raw_text = ""
    extraction_method = "failed"
    integrity_result = None
    try:
        ingest_result = ingest.extract_text(file_path)
        raw_text = ingest_result.get("text", "")
        extraction_method = ingest_result.get("method", "unknown")
        # ingest.py already ran integrity.check_integrity() for us, and
        # only for images/scanned PDFs — do NOT call it again here, that
        # would re-run ELA on images and crash-then-fallback on every
        # plain text/JSON file, polluting the audit trail with false
        # "integrity_check: error" rows.
        integrity_result = ingest_result.get("integrity_result")
        if ingest_result.get("extraction_issues"):
            db.insert_audit_log(case_id, "text_extraction", "flagged",
                                f"{filename}: {ingest_result['extraction_issues']}")
        db.insert_audit_log(case_id, "ingest", "ok", f"{filename} via {extraction_method}")
    except Exception as e:
        db.insert_audit_log(case_id, "ingest", "error", f"{filename}: {e}")

    if integrity_result is not None:
        result_label = "flagged" if integrity_result.get("is_tampered") else "pass"
        db.insert_audit_log(case_id, "integrity_check", result_label, f"{filename}")
    else:
        # Not an image/scanned document — integrity checks don't apply,
        # and that's a normal, expected outcome, not an error.
        integrity_result = {"is_tampered": False, "integrity_score": 1.0,
                            "tamper_score": 0.0, "tamper_level": "not_applicable", "issues": []}
        db.insert_audit_log(case_id, "integrity_check", "skipped",
                             f"{filename}: not an image/scanned document")

    doc_id = db.insert_document(
        case_id=case_id,
        doc_type=doc_type,
        filename=filename,
        file_path=file_path,
        raw_text=raw_text,
        extraction_method=extraction_method,
        integrity_result=integrity_result,
    )

    return {
        "doc_id": doc_id,
        "doc_type": doc_type,
        "filename": filename,
        "integrity_result": integrity_result,
        "text_extracted": bool(raw_text.strip()),
    }


def run_extraction(case_id: str) -> dict:
    """
    Runs field extraction (extract.py -> Gemini, constrained) on every
    document belonging to this case, saves claims, logs per-document.

    Returns: {"case_id": ..., "documents_processed": int, "claims_extracted": int, "failures": [...]}
    Never raises — a single document's extraction failure is logged and
    skipped, it does not abort the rest of the case.
    """
    documents = db.get_documents(case_id)
    claims_extracted = 0
    failures = []

    for doc in documents:
        try:
            result = extract.extract_claims(doc["doc_type"], doc["raw_text"], document_id=doc["doc_id"])
            db.delete_claims_for_document(case_id, doc["doc_id"])
            for claim in result.get("claims", []):
                db.insert_claim(
                    case_id=case_id,
                    doc_id=doc["doc_id"],
                    field=claim["field"],
                    value=claim["value"],
                    unit=claim.get("unit") or "",
                    confidence=claim.get("confidence", 0.0),
                )
                claims_extracted += 1

            if result.get("extraction_issues"):
                db.insert_audit_log(
                    case_id, "extraction", "flagged",
                    f"{doc['filename']}: {result['extraction_issues']}",
                )
            else:
                db.insert_audit_log(
                    case_id, "extraction", "ok",
                    f"{doc['filename']}: {len(result.get('claims', []))} claims",
                )
        except Exception as e:
            failures.append(doc["doc_id"])
            db.insert_audit_log(case_id, "extraction", "error", f"{doc['filename']}: {e}")

    return {
        "case_id": case_id,
        "documents_processed": len(documents),
        "claims_extracted": claims_extracted,
        "failures": failures,
    }


def run_assessment(case_id: str) -> dict:
    """
    Runs contradiction checks + builds the evidence report, then calls
    the deterministic classifier. Saves nothing on its own (the decision
    row is written by get_decision) — this stage's job is to produce
    the facts get_decision needs.

    Returns: {"case_id": ..., "evidence_state": str, "contradictions": [...], "report": {...}}
    """
    case = db.get_case(case_id)
    documents = db.get_documents(case_id)

    # Build claims_by_doc for contradict.py
    claims_by_doc = []
    for doc in documents:
        claims = db.get_claims(case_id, doc["doc_id"])
        claims_by_doc.append({
            "doc_id": doc["doc_id"],
            "doc_type": doc["doc_type"],
            "claims": [{"field": c["field"], "value": c["value"], "unit": c["unit"], "confidence": c["confidence"]} for c in claims],
        })

    extraction_failed = len(documents) > 0 and all(not d["claims"] for d in claims_by_doc)

    contradiction_result = {"contradictions": [], "evidence_coverage": {}}
    try:
        contradiction_result = contradict.check_contradictions(case_id, claims_by_doc)
        result_label = "flagged" if contradiction_result["contradictions"] else "pass"
        db.insert_audit_log(case_id, "contradiction_check", result_label,
                             f"{len(contradiction_result['contradictions'])} contradiction(s)")
    except Exception as e:
        db.insert_audit_log(case_id, "contradiction_check", "error", str(e))

    # --- build the required-evidence checklist for this loan type ---
    required = LOAN_REQUIREMENTS.get(case["loan_type"], []) if case else []
    # A generic bank statement satisfies the bank-history requirement of
    # this loan type; specifically tagged periods remain available for UI use.
    required_bank = next((r for r in required if r.startswith("bank_statement_")), None)
    covered_requirements = set()
    for d in documents:
        category = DOC_TYPE_TO_REQUIREMENT.get(d["doc_type"])
        if category == "bank_statement":
            category = required_bank or "bank_statement"
        elif category and category.startswith("bank_statement_") and category != required_bank:
            category = None
        if category:
            covered_requirements.add(category)
    present_categories = [c for c in covered_requirements if c]
    missing = [req for req in required if req not in covered_requirements]

    # --- signals trust.assess_trust() needs (see trust.py's report shape) ---
    integrity_scores = [d["integrity_result"].get("integrity_score", 1.0)
                         for d in documents if d["integrity_result"]]
    integrity_score = sum(integrity_scores) / len(integrity_scores) if integrity_scores else 1.0
    integrity_flags = [
        f"{d['filename']}: {issue}"
        for d in documents
        for issue in d["integrity_result"].get("issues", [])
    ]
    integrity_flags.extend(
        f"{d['filename']}: tamper or integrity check failed"
        for d in documents
        if d["integrity_result"].get("is_tampered")
        or any("integrity_check_failed" in x for x in d["integrity_result"].get("issues", []))
    )

    # Recency is assessed from verified extracted document dates when available.
    # Missing/invalid dates are surfaced as unknown and do not masquerade as fresh.
    recency_scores = []
    recency_details = []
    now = datetime.now(timezone.utc)
    for doc, doc_claims in zip(documents, claims_by_doc):
        date_value = next((str(c["value"]) for c in doc_claims["claims"]
                           if c["field"] in {"document_date", "statement_period", "issue_date"}), None)
        score = None
        if date_value:
            from dateutil import parser as date_parser
            try:
                parsed = date_parser.parse(date_value, fuzzy=True)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                age_days = max(0, (now - parsed).days)
                score = round(max(0.0, 1.0 - age_days / 365.0), 3)
                recency_scores.append(score)
            except (ValueError, OverflowError):
                pass
        recency_details.append({"doc_id": doc["doc_id"], "filename": doc["filename"],
                                "document_date": date_value, "recency_score": score})
    recency_score = sum(recency_scores) / len(recency_scores) if recency_scores else 0.5

    all_claims = [c for doc in claims_by_doc for c in doc["claims"]]
    confidences = [c.get("confidence", 0.0) for c in all_claims if c.get("confidence") is not None]
    extraction_confidence_avg = sum(confidences) / len(confidences) if confidences else 0.0

    # --- policy/case similarity, via evidence.py's semantic retrieval ---
    situation_text = (
        f"{case['loan_type']} applicant. Documents provided: "
        f"{', '.join(d['doc_type'] for d in documents) or 'none'}. "
        f"Contradictions found: {len(contradiction_result['contradictions'])}."
    )
    policy_matches, case_matches = [], []
    try:
        policy_matches = evidence.find_relevant_policy(situation_text, top_k=3)
        case_matches = evidence.find_similar_cases(situation_text, top_k=3)
        db.insert_audit_log(case_id, "policy_retrieval", "ok",
                             f"{len(policy_matches)} policy, {len(case_matches)} case matches")
    except Exception as e:
        db.insert_audit_log(case_id, "policy_retrieval", "error", str(e))

    similarities = [m["similarity"] for m in policy_matches] + [m["similarity"] for m in case_matches]
    policy_case_similarity_avg = sum(similarities) / len(similarities) if similarities else 0.0

    report = {
        "present_categories": present_categories,
        "integrity_score": integrity_score,
        "tamper_level": "high" if any(d["integrity_result"].get("is_tampered") for d in documents)
                        else ("medium" if integrity_flags else "low"),
        "recency_score": recency_score,
        "document_recency": recency_details,
        "extraction_confidence_avg": extraction_confidence_avg,
        "contradictions": contradiction_result["contradictions"],
        "integrity_flags": integrity_flags,
        "policy_case_similarity_avg": policy_case_similarity_avg,
        "extraction_failed": extraction_failed,
    }

    # trust.assess_trust() is the deterministic classifier — it computes
    # the trust score AND routes to one of the 6 evidence states in a
    # single pure-Python call. No LLM involved (golden rule).
    try:
        trust_result = trust.assess_trust(report, required)
        db.insert_audit_log(case_id, "evidence_classification", "ok", trust_result["evidence_state"])
    except Exception as e:
        trust_result = {"evidence_state": "cannot_conclude", "trust_score": 0, "reasons": []}
        db.insert_audit_log(case_id, "evidence_classification", "error", str(e))

    return {
        "case_id": case_id,
        "evidence_state": trust_result["evidence_state"],
        "trust_score": trust_result["trust_score"],
        "reasons": trust_result.get("reasons", []),
        "contradictions": contradiction_result["contradictions"],
        "missing_evidence": missing,
        "recency_score": recency_score,
        "document_recency": recency_details,
        "tamper_level": report["tamper_level"],
        "policy_matches": policy_matches,
        "case_matches": case_matches,
        "report": report,
    }


def get_decision(case_id: str) -> dict:
    """
    Runs trust scoring + explanation generation and returns the §4.4
    final decision payload. Also saves it to the decisions table.

    Always returns a valid payload, even on total failure (degrades to
    evidence_state="cannot_conclude", trust_score=0).
    """
    # run_assessment() already produced both the evidence_state AND the
    # trust_score in one deterministic call (trust.assess_trust) — no
    # need to score twice.
    assessment = run_assessment(case_id)
    evidence_state = assessment["evidence_state"]
    trust_score = assessment["trust_score"]

    # citations: raw matched policy clauses / historical cases from
    # evidence.py's retrieval, reshaped into explain.py's {"type","ref"} shape.
    citations = (
        [{"type": "policy", "ref": m["clause_id"]} for m in assessment["policy_matches"]]
        + [{"type": "historical_case", "ref": m["case_id"]} for m in assessment["case_matches"]]
    )

    facts = {
        "contradictions": assessment["contradictions"],
        "missing_evidence": assessment["missing_evidence"],
    }

    try:
        explanation_text = explain.generate_explanation(facts, evidence_state, citations)
        db.insert_audit_log(case_id, "explanation", "ok", "")
    except Exception as e:
        explanation_text = f"Evidence state: {evidence_state}. {explain._closing_line_for_state(evidence_state)}"
        db.insert_audit_log(case_id, "explanation", "error", str(e))

    info_request = ""
    if assessment["missing_evidence"]:
        try:
            info_request = explain.generate_info_request(assessment["missing_evidence"])
        except Exception as e:
            info_request = "Please upload the missing documents to proceed."
            db.insert_audit_log(case_id, "info_request", "error", str(e))

    recommendation = _recommendation_for_state(evidence_state)

    db.upsert_decision(
        case_id=case_id,
        evidence_state=evidence_state,
        trust_score=trust_score,
        recommendation=recommendation,
        explanation=explanation_text,
        citations=citations,
        missing_evidence=assessment["missing_evidence"],
    )
    db.update_case_status(case_id, evidence_state)

    return {
        "case_id": case_id,
        "evidence_state": evidence_state,
        "trust_score": trust_score,
        "recommendation": recommendation,
        "explanation": explanation_text,
        "info_request": info_request,
        "citations": citations,
        "contradictions": assessment["contradictions"],
        "missing_evidence": assessment["missing_evidence"],
        "reasons": assessment.get("reasons", []),
        "recency_score": assessment.get("recency_score", 0.5),
        "document_recency": assessment.get("document_recency", []),
        "tamper_level": assessment.get("tamper_level", "unknown"),
        "audit_trail": db.get_audit_trail(case_id),
    }


def _recommendation_for_state(evidence_state: str) -> str:
    """
    Deterministic mapping from evidence_state to a recommendation label.
    NEVER "APPROVE"/"REJECT" — this system supports a human officer's
    decision, it does not make one (golden rule).
    """
    return {
        "sufficient": "PROCEED_WITH_GRADED_RECOMMENDATION",
        "incomplete": "REQUEST_MISSING_DOCUMENTS",
        "conflicting": "ESCALATE_TO_HUMAN",
        "questionable_quality": "ESCALATE_TO_HUMAN",
        "needs_more_info": "REQUEST_SPECIFIC_INFO",
        "cannot_conclude": "ESCALATE_TO_HUMAN",
    }.get(evidence_state, "ESCALATE_TO_HUMAN")


def escalate_case(case_id: str) -> None:
    """Marks a case for human review (manual escalation, e.g. officer clicks a button)."""
    db.update_case_status(case_id, "escalated_to_human")
    db.insert_audit_log(case_id, "manual_escalation", "ok", "officer escalated case")


def get_audit_trail(case_id: str) -> list:
    """Returns the full, ordered audit log for a case."""
    return db.get_audit_trail(case_id)


# ---------------------------------------------------------------------------
# __main__ demo — runs the whole pipeline end-to-end on 2 sample "documents"
# (plain .txt stand-ins, to keep this test dependency-free — swap in real
# PDFs/images to exercise the OCR and ELA paths in ingest.py/integrity.py)
# so you can verify the chain before touching Streamlit.
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import tempfile
    from pathlib import Path

    db.init_db()

    tmp_dir = Path(tempfile.mkdtemp(prefix="kubera_demo_"))
    payslip_path = tmp_dir / "payslip.txt"
    payslip_path.write_text("Payslip - ABC Tech Solutions - Monthly Income: 70000 INR")

    bank_path = tmp_dir / "statement.txt"
    bank_path.write_text("Bank Statement - Average monthly credits observed")

    print("=== KUBERA v2 — app_core.py demo ===\n")

    case_id = create_case("personal_loan")
    print(f"1. create_case -> {case_id}")

    doc1 = add_document(case_id, str(payslip_path), "payslip")
    print(f"2. add_document (payslip) -> {doc1}")

    doc2 = add_document(case_id, str(bank_path), "bank_statement")
    print(f"3. add_document (bank_statement) -> {doc2}")

    extraction = run_extraction(case_id)
    print(f"4. run_extraction -> {extraction}")

    assessment = run_assessment(case_id)
    print(f"5. run_assessment -> evidence_state={assessment['evidence_state']}")

    decision = get_decision(case_id)
    print("\n6. get_decision (final §4.4 payload):")
    for k, v in decision.items():
        if k != "audit_trail":
            print(f"   {k}: {v}")

    print("\n7. get_audit_trail:")
    for entry in get_audit_trail(case_id):
        print(f"   [{entry['timestamp']}] {entry['step']} -> {entry['result']} ({entry['detail']})")

    print(f"\nDemo files written to {tmp_dir} — safe to delete.")
