"""
evaluate.py — labeled evaluation harness for KUBERA v2.

Addresses the judge's #1 priority finding: "no actual sample documents,
no expected-vs-actual state tracked in a table." This script builds a
small set of synthetic-but-realistic cases, each with a *labeled expected
evidence_state*, runs them through the real pipeline (app_core.py, same
code path the Streamlit app uses), and prints a pass/fail table plus a
summary line you can quote directly in a pitch ("N/M cases resolved
correctly").

Deliberately dependency-free: every "document" here is a plain .txt file,
so this runs with or without tesseract installed and with or without a
GEMINI_API_KEY set (extract.py's regex fallback is used when there's no
key — see .env.example). This proves the deterministic decision engine
(trust.py) end-to-end; it does NOT exercise OCR or ELA tamper detection
on real images — do that manually via the Streamlit UI with a real photo
(see README.md §5.7) since a synthetic tamper case can't be faked
losslessly as plain text.

Run it:
    python evaluate.py
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import app_core
import db


def _write(tmp_dir: Path, name: str, text: str) -> str:
    p = tmp_dir / name
    p.write_text(text)
    return str(p)


def build_cases(tmp_dir: Path) -> list[dict]:
    """
    Each case is: label, loan_type, a list of (doc_type, filename, text),
    and the evidence_state we expect trust.py to route to. Text is plain
    English on purpose — extract.py's regex fallback can find the numbers
    it needs even with no LLM key, so this eval is honest either way.
    """
    return [
        {
            "label": "sufficient — complete, consistent personal loan",
            "loan_type": "personal_loan",
            "docs": [
                ("kyc", "kyc.txt", "KYC Document - Name: Ananya Rao - PAN: ABCDE1234F"),
                ("payslip", "payslip.txt", "Payslip - Ananya Rao - Monthly Income: 65000 INR"),
                ("bank_statement", "statement.txt",
                 "Bank Statement - Ananya Rao - Average monthly credits: 64000 INR"),
            ],
            "expected_state": "sufficient",
        },
        {
            "label": "incomplete — missing bank statement for personal loan",
            "loan_type": "personal_loan",
            "docs": [
                ("kyc", "kyc.txt", "KYC Document - Name: Rohit Verma - PAN: XYZAB5678C"),
                ("payslip", "payslip.txt", "Payslip - Rohit Verma - Monthly Income: 50000 INR"),
            ],
            "expected_state": "incomplete",
        },
        {
            "label": "conflicting — mismatched applicant name across documents",
            "loan_type": "personal_loan",
            "docs": [
                ("kyc", "kyc.txt", "KYC Document - Name: Priya Sharma - PAN: LMNOP4321Q"),
                ("payslip", "payslip.txt", "Payslip - Priya Sharma - Monthly Income: 58000 INR"),
                ("bank_statement", "statement.txt",
                 "Bank Statement - Priyanka S Sharma - Average monthly credits: 57000 INR"),
            ],
            "expected_state": "conflicting",
        },
        {
            "label": "conflicting — income mismatch between payslip and bank statement",
            "loan_type": "personal_loan",
            "docs": [
                ("kyc", "kyc.txt", "KYC Document - Name: Karan Mehta - PAN: QRSTU8765V"),
                ("payslip", "payslip.txt", "Payslip - Karan Mehta - Monthly Income: 90000 INR"),
                ("bank_statement", "statement.txt",
                 "Bank Statement - Karan Mehta - Average monthly credits: 22000 INR"),
            ],
            "expected_state": "conflicting",
        },
        {
            "label": "needs_more_info — every category present but claims are thin",
            "loan_type": "gold_loan",
            "docs": [
                ("kyc", "kyc.txt", "KYC Document - Name: Sunita Iyer"),
                ("gold_valuation_certificate", "gold.txt", "Gold valuation certificate on file."),
            ],
            "expected_state": "needs_more_info",
        },
    ]


def run_eval() -> None:
    db.init_db()
    tmp_dir = Path(tempfile.mkdtemp(prefix="kubera_eval_"))
    cases = build_cases(tmp_dir)

    rows = []
    for case in cases:
        case_id = app_core.create_case(case["loan_type"])
        for doc_type, filename, text in case["docs"]:
            path = _write(tmp_dir, f"{case_id}_{filename}", text)
            app_core.add_document(case_id, path, doc_type)

        app_core.run_extraction(case_id)
        assessment = app_core.run_assessment(case_id)
        actual_state = assessment["evidence_state"]
        expected_state = case["expected_state"]

        rows.append({
            "label": case["label"],
            "expected": expected_state,
            "actual": actual_state,
            "trust_score": assessment.get("trust_score"),
            "pass": actual_state == expected_state,
            "case_id": case_id,
        })

    print("=== KUBERA v2 — evaluation run ===\n")
    print(f"{'Result':<6} {'Expected':<20} {'Actual':<20} {'Score':<7} Case")
    print("-" * 90)
    passed = 0
    for r in rows:
        mark = "PASS" if r["pass"] else "FAIL"
        passed += r["pass"]
        print(f"{mark:<6} {r['expected']:<20} {r['actual']:<20} "
              f"{str(r['trust_score']):<7} {r['label']}")

    print("-" * 90)
    print(f"\n{passed}/{len(rows)} cases resolved to the expected evidence_state.")
    if passed < len(rows):
        print("Failures above are worth reading closely before a demo — either the")
        print("test case's expectation is wrong, or trust.py's thresholds need a look.")

    print("\nNote: this harness proves the deterministic routing in trust.py end to")
    print("end. It does not cover questionable_quality (needs a real tampered image)")
    print("or cannot_conclude (needs a borderline low-signal case) — exercise those")
    print("manually via `streamlit run app.py` per README.md §5.7, and add labeled")
    print("real documents (payslips/KYC/bank statements — clean, conflicting, and")
    print("tampered copies) to data/ as you collect them, per the judge's report.")


if __name__ == "__main__":
    run_eval()
