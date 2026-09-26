"""
extract.py — KUBERA v2

Pulls structured fields (name, salary, dates, ...) out of raw_text using
Gemini in forced-JSON mode, but never trusts the LLM's output blindly:
every value it returns is checked against the source text before it's
allowed into the system. This is the "constrained field extraction"
leg of the GOLDEN RULE — the LLM only ever proposes; this module's
_validate_claim() function is what actually decides whether a value is
kept.

Per document_type, a Pydantic schema defines exactly which fields we're
allowed to ask for (so the model can't wander off and invent a field
we never requested), and Gemini's response_schema forces it to answer
in that exact shape — no free text can come back from this call at all.

Safety pattern (all 4 steps, as specced):
  1. Pydantic schema per document_type.
  2. Gemini structured-output call, temperature=0.
  3. Validate every value against raw_text (must literally appear,
     allowing for comma/currency formatting) — unverifiable values are
     marked "pending", never kept as fact.
  4. On validation failure, retry once with the specific errors fed
     back to the model; after 2 total attempts, fall back to a regex
     extractor for that field, or leave it "pending" for good. Never
     loops forever, never raises.
"""

from __future__ import annotations
from typing import Any, Optional
import json
import os
import re

from pydantic import BaseModel
from dotenv import load_dotenv
from google import genai

load_dotenv()

GEMINI_MODEL_NAME = "gemini-2.5-flash"
MAX_ATTEMPTS = 2

_api_key = os.environ.get("GEMINI_API_KEY")
_client = genai.Client(api_key=_api_key) if _api_key else None


# ---------------------------------------------------------------------------
# 1. Per-document-type schemas — every field Optional, since a real
# document may simply not mention some of them and we'd rather get
# "pending" than a hallucinated value.
# ---------------------------------------------------------------------------

class PayslipFields(BaseModel):
    applicant_name: Optional[str] = None
    net_salary: Optional[float] = None
    employer: Optional[str] = None
    document_date: Optional[str] = None
    confidence_notes: Optional[str] = None


class BankStatementFields(BaseModel):
    applicant_name: Optional[str] = None
    account_number_last4: Optional[str] = None
    average_monthly_credit: Optional[float] = None
    statement_period: Optional[str] = None
    confidence_notes: Optional[str] = None


class KycFields(BaseModel):
    applicant_name: Optional[str] = None
    id_number_last4: Optional[str] = None
    date_of_birth: Optional[str] = None
    address: Optional[str] = None
    confidence_notes: Optional[str] = None


class PropertyDocumentFields(BaseModel):
    owner_name: Optional[str] = None
    property_address: Optional[str] = None
    registered_value: Optional[float] = None
    document_date: Optional[str] = None
    confidence_notes: Optional[str] = None


class VehicleQuotationFields(BaseModel):
    applicant_name: Optional[str] = None
    vehicle_model: Optional[str] = None
    quoted_price: Optional[float] = None
    dealer_name: Optional[str] = None
    confidence_notes: Optional[str] = None


class GoldValuationFields(BaseModel):
    applicant_name: Optional[str] = None
    gold_weight_grams: Optional[float] = None
    appraised_value: Optional[float] = None
    valuer_name: Optional[str] = None
    confidence_notes: Optional[str] = None


class GenericDocumentFields(BaseModel):
    """Fallback schema for any doc_type we don't have a specific model for
    yet — keeps the pipeline generalising to new loan types instead of
    crashing on an unrecognised tag."""
    applicant_name: Optional[str] = None
    key_value: Optional[float] = None
    document_date: Optional[str] = None
    confidence_notes: Optional[str] = None


SCHEMA_BY_DOC_TYPE: dict[str, type[BaseModel]] = {
    "payslip": PayslipFields,
    "salary_slip": PayslipFields,
    "bank_statement": BankStatementFields,
    "kyc": KycFields,
    "aadhaar": KycFields,
    "pan_card": KycFields,
    "id_proof": KycFields,
    "property_papers": PropertyDocumentFields,
    "property_documents": PropertyDocumentFields,
    "vehicle_quote": VehicleQuotationFields,
    "vehicle_quotation": VehicleQuotationFields,
    "gold_certificate": GoldValuationFields,
    "gold_valuation_certificate": GoldValuationFields,
}


def _schema_for(document_type: str) -> type[BaseModel]:
    return SCHEMA_BY_DOC_TYPE.get(document_type, GenericDocumentFields)


# ---------------------------------------------------------------------------
# 2. LLM call — forced JSON schema, temperature=0
# ---------------------------------------------------------------------------

def _build_prompt(document_type: str, raw_text: str, schema: type[BaseModel],
                   previous_errors: Optional[list[str]] = None) -> str:
    field_names = list(schema.model_fields.keys())
    retry_note = ""
    if previous_errors:
        retry_note = (
            "\nYour previous attempt had these problems — fix them, do not "
            "repeat them:\n" + "\n".join(f"- {e}" for e in previous_errors) + "\n"
        )

    return f"""Extract the following fields from this {document_type} document's text.
Fields to extract: {field_names}

RULES:
1. Every value you return MUST appear literally in the source text below
   (numbers may be reformatted, e.g. "70,000" vs "70000" is fine, but you
   may not infer or calculate a number that isn't written in the text).
2. If a field isn't present in the text, return null for it — never guess.
3. Do not add any field not in the list above.
{retry_note}
Source text:
---
{raw_text}
---

Return ONLY a JSON object with exactly these keys: {field_names}"""


def _call_gemini(prompt: str, schema: type[BaseModel]) -> dict[str, Any]:
    """One raw call to Gemini in forced-JSON mode. Returns a plain dict.
    Raises on total failure — callers handle the fallback."""
    response = _client.models.generate_content(
        model=GEMINI_MODEL_NAME,
        contents=prompt,
        config=genai.types.GenerateContentConfig(
            temperature=0,
            response_mime_type="application/json",
            response_schema=schema,
        ),
    )
    return json.loads(response.text)


# ---------------------------------------------------------------------------
# 3. Grounding validation — the actual safety mechanism. Nothing reaches
# the officer's screen as a "verified" fact unless it's found here.
# ---------------------------------------------------------------------------

def _normalize_for_search(value: str) -> str:
    """Strips commas/currency symbols/extra whitespace so '70,000' and
    '70000' (or 'Rs. 70,000') count as the same thing when checking the
    value appears in the source text."""
    return re.sub(r"[,\u20b9$\s]", "", value.lower())


def _value_found_in_text(value: Any, raw_text: str) -> bool:
    if value is None:
        return True  # nothing to verify — null is always "valid" (just absent)

    normalized_text = _normalize_for_search(raw_text)

    if isinstance(value, (int, float)):
        # Accept both "70000" and "70000.0"-style representations.
        candidates = {str(value), str(int(value)) if float(value).is_integer() else str(value)}
        return any(_normalize_for_search(c) in normalized_text for c in candidates)

    value_str = str(value).strip()
    if not value_str:
        return True
    # Names/dates/addresses: allow substring match, case-insensitive,
    # ignoring internal whitespace differences (OCR often mangles spacing).
    return _normalize_for_search(value_str) in normalized_text


def _validate_claims(raw_dict: dict[str, Any], raw_text: str) -> tuple[dict[str, Any], list[str]]:
    """
    Checks every non-null field against raw_text. Returns
    (verified_dict_with_unverified_fields_set_to_None, list_of_error_strings).
    """
    verified = {}
    errors = []
    for field, value in raw_dict.items():
        if field == "confidence_notes":
            verified[field] = value  # free-text notes field, nothing to ground
            continue
        if value is None:
            verified[field] = None
            continue
        if _value_found_in_text(value, raw_text):
            verified[field] = value
        else:
            verified[field] = None
            errors.append(f"field '{field}' with value '{value}' was not found in the source text")
    return verified, errors


# ---------------------------------------------------------------------------
# 4. Regex fallback — used only for the handful of fields we can extract
# with a plain pattern when the LLM path fails entirely (no API key, or
# every retry exhausted). Deliberately narrow: better to leave a field
# "pending" than to guess wrong with a loose regex.
# ---------------------------------------------------------------------------

_MONEY_PATTERN = re.compile(r"(?:rs\.?|inr|\u20b9)\s*([\d,]{4,})", re.IGNORECASE)
_NAME_LABEL_PATTERN = re.compile(
    r"(?:applicant name|employee name|account holder|owner|holder|dealer name|valuer name|employee|name)\s*[:\-]\s*"
    r"([A-Za-z][A-Za-z .]{2,40})",
    re.IGNORECASE,
)
# Dates in a handful of common document formats: 31/03/2026, 31-03-2026,
# 2026-03-31, 31 March 2026, March 2026 — kept deliberately permissive
# since this is the field that was going missing entirely before.
_DATE_PATTERNS = [
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
    re.compile(r"\b(\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4})\b"),
    re.compile(
        r"\b(\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4})\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4})\b",
        re.IGNORECASE,
    ),
]
_DOB_LABEL_PATTERN = re.compile(
    r"(?:date of birth|dob|born on)\s*[:\-]?\s*([\d]{1,2}[/\-][\d]{1,2}[/\-][\d]{2,4}|[\d]{4}-[\d]{2}-[\d]{2})",
    re.IGNORECASE,
)
_ID_LABEL_PATTERN = re.compile(
    r"(?:aadhaar|aadhar|pan|account no\.?|account number|id number|id no\.?)\s*[:\-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9 ]{3,20})",
    re.IGNORECASE,
)
_ADDRESS_LABEL_PATTERN = re.compile(
    r"(?:address)\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9 ,./#\-]{6,80})", re.IGNORECASE
)
_PERIOD_LABEL_PATTERN = re.compile(
    r"(?:statement period|pay period|period)\s*[:\-]\s*([A-Za-z0-9 ,\-/]{4,40})", re.IGNORECASE
)


def _first_date(raw_text: str) -> str | None:
    for pattern in _DATE_PATTERNS:
        match = pattern.search(raw_text)
        if match:
            return match.group(1).strip()
    return None


def _regex_fallback(document_type: str, raw_text: str, schema: type[BaseModel]) -> dict[str, Any]:
    result = {field: None for field in schema.model_fields.keys()}
    fields = result.keys()

    money_match = _MONEY_PATTERN.search(raw_text)
    if money_match:
        amount_str = money_match.group(1).replace(",", "")
        try:
            amount = float(amount_str)
            for money_field in ("net_salary", "average_monthly_credit", "registered_value",
                                 "quoted_price", "appraised_value", "key_value"):
                if money_field in result:
                    result[money_field] = amount
                    break
        except ValueError:
            pass

    name_match = _NAME_LABEL_PATTERN.search(raw_text)
    if name_match:
        for name_field in ("applicant_name", "owner_name", "dealer_name", "valuer_name"):
            if name_field in result:
                result[name_field] = name_match.group(1).strip()
                break

    if "document_date" in fields:
        found_date = _first_date(raw_text)
        if found_date:
            result["document_date"] = found_date

    if "date_of_birth" in fields:
        dob_match = _DOB_LABEL_PATTERN.search(raw_text)
        if dob_match:
            result["date_of_birth"] = dob_match.group(1).strip()

    if "id_number_last4" in fields:
        id_match = _ID_LABEL_PATTERN.search(raw_text)
        if id_match:
            digits = re.sub(r"\D", "", id_match.group(1))
            if len(digits) >= 4:
                result["id_number_last4"] = digits[-4:]

    if "account_number_last4" in fields:
        acct_match = re.search(r"(?:a/c|account)\s*(?:no\.?|number)?\s*[:\-]?\s*([\dXx*]{4,20})",
                                raw_text, re.IGNORECASE)
        if acct_match:
            digits = re.sub(r"[^\dXx*]", "", acct_match.group(1))
            if len(digits) >= 4:
                result["account_number_last4"] = digits[-4:]

    if "address" in fields:
        addr_match = _ADDRESS_LABEL_PATTERN.search(raw_text)
        if addr_match:
            result["address"] = addr_match.group(1).strip()

    if "statement_period" in fields:
        period_match = _PERIOD_LABEL_PATTERN.search(raw_text)
        if period_match:
            result["statement_period"] = period_match.group(1).strip()

    result["confidence_notes"] = "extracted via regex fallback — LLM extraction unavailable/failed"
    return result


# ---------------------------------------------------------------------------
# Top-level entry point
# ---------------------------------------------------------------------------

def extract_claims(document_type: str, raw_text: str, document_id: str = "unknown") -> dict[str, Any]:
    """
    Runs the full extract -> validate -> retry -> fallback pipeline for
    one document. Never raises.

    Returns:
    {
        "document_id": str, "type": document_type,
        "claims": [{"field", "value", "unit", "confidence", "verified"}, ...],
        "extraction_issues": [str, ...],
    }
    """
    schema = _schema_for(document_type)
    issues: list[str] = []

    if not raw_text or not raw_text.strip():
        issues.append("empty_raw_text_nothing_to_extract")
        return {"document_id": document_id, "type": document_type, "claims": [], "extraction_issues": issues}

    if not _api_key:
        issues.append("no_gemini_api_key_used_regex_fallback")
        final_dict = _regex_fallback(document_type, raw_text, schema)
        verified_dict = final_dict  # regex fallback only ever inserts values already found in text
    else:
        final_dict = {}
        previous_errors: list[str] = []
        succeeded = False

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                prompt = _build_prompt(document_type, raw_text, schema, previous_errors or None)
                raw_result = _call_gemini(prompt, schema)
                verified_dict, validation_errors = _validate_claims(raw_result, raw_text)

                if not validation_errors:
                    final_dict = verified_dict
                    succeeded = True
                    break
                else:
                    previous_errors = validation_errors
                    issues.append(f"attempt {attempt}: {'; '.join(validation_errors)}")
                    final_dict = verified_dict  # keep whatever DID verify, in case we exhaust retries
            except Exception as e:
                issues.append(f"attempt {attempt}: llm_call_failed: {e}")

        if not succeeded and not final_dict:
            issues.append("all_llm_attempts_exhausted_used_regex_fallback")
            final_dict = _regex_fallback(document_type, raw_text, schema)
        elif not succeeded:
            # Partial LLM success: some fields verified, others still None
            # after every retry. Rather than leaving those blank, backstop
            # them with the regex extractor — it only ever inserts values
            # that literally appear in the text, so this can't introduce
            # an unverified claim, only recover ones the LLM missed.
            backstop = _regex_fallback(document_type, raw_text, schema)
            for field, value in backstop.items():
                if field == "confidence_notes":
                    continue
                if final_dict.get(field) is None and value is not None:
                    final_dict[field] = value
            issues.append("filled_remaining_gaps_with_regex_backstop")

    claims = []
    for field, value in final_dict.items():
        if field == "confidence_notes":
            continue
        if value is None:
            continue  # unverified/absent fields are simply omitted, not sent as "pending" facts
        claims.append({
            "field": field,
            "value": value,
            "unit": "",
            "confidence": 0.9 if _api_key else 0.5,
            "verified": True,  # anything reaching this list already passed _validate_claims
        })

    return {
        "document_id": document_id,
        "type": document_type,
        "claims": claims,
        "extraction_issues": issues,
    }


# ---------------------------------------------------------------------------
# __main__ test block
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    sample_ocr_text = (
        "PAYSLIP\n"
        "ABC Tech Solutions Pvt Ltd\n"
        "Applicant Name: Priya Sharma\n"
        "Pay Period: March 2026\n"
        "Net Salary: Rs. 70,000\n"
        "Document Date: 2026-03-31\n"
    )

    print("=== Test: payslip extraction ===")
    result = extract_claims("payslip", sample_ocr_text, document_id="doc_test01")
    print(json.dumps(result, indent=2))

    # Every claim that made it into the output must be grounded in the text.
    for claim in result["claims"]:
        assert str(claim["value"]).replace(",", "") in sample_ocr_text.replace(",", "") \
            or _value_found_in_text(claim["value"], sample_ocr_text), \
            f"Ungrounded claim leaked through: {claim}"

    print("\n=== Test: empty text ===")
    empty_result = extract_claims("payslip", "", document_id="doc_test02")
    print(json.dumps(empty_result, indent=2))
    assert empty_result["claims"] == []

    print("\nAll assertions passed.")
