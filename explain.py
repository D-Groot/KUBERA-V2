"""
explain.py — KUBERA v2

THE ONLY MODULE ALLOWED TO PRODUCE FREE-TEXT PROSE.

Everything upstream (extract.py, contradict.py, evidence.py, trust.py) is
deterministic and hands this module plain facts. This module's only job
is to phrase those facts as readable prose for the officer — it must
never add outside knowledge, never invent numbers, and never state a
decision (approve/reject) itself, because this system supports a human
officer's decision, it never makes one.

Two layers of safety, both mandatory:
  1. The PROMPT tells the LLM exactly what it may and may not say.
  2. The FIREWALL (safe_render) never trusts the prompt to have worked —
     it re-scans every LLM output and swaps in a deterministic fallback
     built straight from the facts dict if anything banned slipped through.

Never show unfiltered LLM output to the officer. Ever.
"""

from __future__ import annotations
from typing import Any
import os
import re

from dotenv import load_dotenv
from google import genai

load_dotenv()

# ---------------------------------------------------------------------------
# Gemini setup
# ---------------------------------------------------------------------------

GEMINI_MODEL_NAME = "gemini-2.5-flash"

# Read the key from an environment variable — never hardcode API keys in
# source. Set this with: export GEMINI_API_KEY="your-key-here" or a .env file
_api_key = os.environ.get("GEMINI_API_KEY")
_client = genai.Client(api_key=_api_key) if _api_key else None


def _call_model(prompt: str) -> str:
    """
    One raw call to Gemini at temperature=0 (deterministic, least-creative
    output — we want the LLM to phrase facts consistently, not to be
    creative). Returns the response text, or an empty string on failure
    (callers treat that the same as any other firewall miss).
    """
    response = _client.models.generate_content(
        model=GEMINI_MODEL_NAME,
        contents=prompt,
        config=genai.types.GenerateContentConfig(temperature=0),
    )
    return response.text.strip() if response and response.text else ""


# ---------------------------------------------------------------------------
# The output firewall — this is the module's most important function.
# Every single string that could reach the officer's screen must pass
# through safe_render() first. No exceptions.
# ---------------------------------------------------------------------------

# Words/patterns that would imply KUBERA itself made a decision, or used
# language it has no grounds for (a bare number it invented, an accusation
# of fraud, etc). This system explains evidence — it never judges it.
# Compiled once at import time for speed; case-insensitive.
_BANNED_PATTERN = re.compile(
    r"approved|rejected|fraud|suspicious|defaulter|\d+%|score of",
    re.IGNORECASE,
)


def _contains_banned_content(text: str) -> bool:
    """True if the text matches any banned word/pattern."""
    return bool(_BANNED_PATTERN.search(text))


def safe_render(text: str, fallback: str) -> str:
    """
    The firewall. Scans `text` (assumed to be raw LLM output) for banned
    words/patterns. If anything matches, we throw the LLM text away
    entirely and return `fallback` instead — a deterministic, template-
    built string that was constructed directly from the facts dict, with
    no LLM involvement at all.

    We never try to "patch" or strip the offending word from the LLM text
    and reuse the rest of it — a model that used one banned word could
    easily have gotten other things wrong too, so the whole string is
    considered untrustworthy and discarded.
    """
    if not text or _contains_banned_content(text):
        return fallback
    return text


# ---------------------------------------------------------------------------
# Deterministic fallback templates — built with plain string formatting,
# zero LLM involvement. These are what the officer sees whenever the
# firewall trips, so they must always be safe and always be constructible
# straight from the facts dict (never leave the officer with nothing).
# ---------------------------------------------------------------------------

_STATE_CLOSING_LINES = {
    # "incomplete"/"needs_more_info": the officer hasn't been asked to
    # review anything yet — the case simply isn't complete enough to
    # assess. Say that, not "prepared for review", or the officer reads
    # it as escalated when it's actually just waiting on paperwork.
    "incomplete": "This case cannot be assessed yet — the missing document(s) above must be provided first.",
    "needs_more_info": "Evidence is close to complete; one targeted follow-up is needed before a confident assessment can be made.",
    # These three are the states that genuinely warrant a human look —
    # a real conflict, a quality/tamper concern, or a case the scoring
    # engine can't responsibly call either way.
    "conflicting": "This case has been prepared for a human officer's review due to the contradiction(s) above.",
    "questionable_quality": "This case has been prepared for a human officer's review due to the document quality/integrity concern(s) above.",
    "cannot_conclude": "The available evidence does not support a confident assessment; this case is prepared for a human officer's review rather than a guess.",
    # "sufficient": evidence is complete, consistent, and clean — hand the
    # officer a confident summary instead of implying more work is needed.
    "sufficient": "Evidence is complete, internally consistent, and unflagged — this summary is ready to support the officer's decision.",
}


def _closing_line_for_state(evidence_state: str) -> str:
    return _STATE_CLOSING_LINES.get(
        evidence_state,
        "This case has been prepared for a human officer's review.",
    )


def _fallback_explanation(facts: dict[str, Any], evidence_state: str, citations: list[dict[str, Any]]) -> str:
    """
    Plain-template version of the explanation, built with no LLM call.
    Deliberately simple and a little dry — safety over eloquence.
    """
    lines = [f"Evidence state: {evidence_state}."]

    contradictions = facts.get("contradictions", [])
    if contradictions:
        for c in contradictions:
            lines.append(
                f"{c.get('field', 'A field')} differs between "
                f"{c.get('source_a', 'source A')} ({c.get('value_a', '?')}) and "
                f"{c.get('source_b', 'source B')} ({c.get('value_b', '?')})."
            )

    missing = facts.get("missing_evidence", [])
    if missing:
        lines.append("Missing required evidence: " + ", ".join(missing) + ".")

    if citations:
        cite_strings = [f"[{c.get('ref', c.get('type', 'source'))}]" for c in citations]
        lines.append("Related references: " + ", ".join(cite_strings) + ".")

    lines.append(_closing_line_for_state(evidence_state))
    return " ".join(lines)


def _fallback_info_request(missing_evidence: list[str]) -> str:
    """Plain-template version of the 'please upload X' message."""
    if not missing_evidence:
        return "No additional documents are required at this time."
    items = ", ".join(missing_evidence)
    return f"Please upload the following document(s) to proceed: {items}."


# ---------------------------------------------------------------------------
# 1. Grounded explanation generation
# ---------------------------------------------------------------------------

def _build_explanation_prompt(facts: dict[str, Any], evidence_state: str,
                               citations: list[dict[str, Any]]) -> str:
    """
    Builds the strict, grounded prompt. Every instruction here exists to
    stop the model from doing something we don't want — read them as a
    checklist, not decoration.
    """
    closing_guidance = _closing_line_for_state(evidence_state)
    prompt = f"""You are writing a short factual summary for a loan officer.

Evidence state (already decided by deterministic code, do not question or restate as a decision): {evidence_state}

Facts (use ONLY these — do not add outside knowledge, do not use general
knowledge about loans or banking beyond what is listed here):
{facts}

Citations available (cite these, do not invent others):
{citations}

STRICT RULES — follow every one of these exactly:
1. Use ONLY the facts listed above. Do not add outside knowledge.
2. Never use these words, in any form: approved, rejected, fraud,
   suspicious, score, %, probability. This system never states a
   decision — it only describes evidence for a human officer.
3. Never compute new numbers. Only quote numbers that appear in the
   facts above, exactly as given.
4. Every sentence must cite its source in square brackets, e.g.
   [payslip.pdf] or [RBI Fair Practices Code, Clause 5.2].
5. Write 2-4 plain sentences. No bullet points, no headers, no markdown.
6. Do not speculate about why a discrepancy exists — state only that it
   exists, using the facts given.
7. Only say a case is "prepared for human review" or similar if the
   evidence state is conflicting, questionable_quality, or
   cannot_conclude. For incomplete or needs_more_info, say what is
   still missing instead — that is a paperwork gap, not an escalation.
   For sufficient, say the evidence is complete and consistent, not
   that it needs review. Your closing sentence should convey this idea
   in your own words: "{closing_guidance}"

Write the summary now."""
    return prompt


def generate_explanation(facts: dict[str, Any], evidence_state: str,
                          citations: list[dict[str, Any]]) -> str:
    """
    Generates a grounded, human-readable explanation of the case evidence.

    Args:
        facts: structured facts dict, e.g. the output of trust.assess_trust()
               plus contradiction/missing_evidence detail. Should already
               be free of anything the LLM shouldn't see (this function
               doesn't filter the input, only the output).
        evidence_state: one of the 6 states, already decided by trust.py.
        citations: list of {"type": ..., "ref": ...} dicts.

    Returns:
        A safe string — either the LLM's grounded explanation (if it
        passed the firewall) or a deterministic fallback (if it didn't).
        Callers never need to call safe_render() themselves; it's applied
        here before returning.
    """
    fallback = _fallback_explanation(facts, evidence_state, citations)

    if not _api_key:
        # No API key configured — don't crash the demo, just use the
        # deterministic fallback. Still fully functional, just less prose-y.
        return fallback

    prompt = _build_explanation_prompt(facts, evidence_state, citations)

    try:
        raw_text = _call_model(prompt)
    except Exception:
        # Any API failure (rate limit, network, etc) falls back safely
        # rather than crashing the officer's screen mid-demo.
        raw_text = ""

    return safe_render(raw_text, fallback)


# ---------------------------------------------------------------------------
# 2. Info-request phrasing ("please upload X")
# ---------------------------------------------------------------------------

def _build_info_request_prompt(missing_evidence: list[str]) -> str:
    """Same LLM-phrasing-of-a-template pattern as the explanation prompt,
    just for a much simpler, narrower task."""
    prompt = f"""You are writing a short, polite message to a loan officer
asking them to collect specific missing documents from an applicant.

Missing document categories: {missing_evidence}

STRICT RULES:
1. Use ONLY the document categories listed above. Do not invent others.
2. Never use these words, in any form: approved, rejected, fraud,
   suspicious, score, %, probability.
3. Write 1-2 plain sentences. No bullet points, no markdown.
4. Do not explain why the documents are needed beyond naming them.

Write the message now."""
    return prompt


def generate_info_request(missing_evidence: list[str]) -> str:
    """
    Generates a "please upload X" message for the officer to send to the
    applicant. Same pattern as generate_explanation: LLM phrases a
    template, output always passes through the firewall before returning.
    """
    fallback = _fallback_info_request(missing_evidence)

    if not missing_evidence:
        return fallback  # nothing to ask for, no need to call the LLM at all

    if not _api_key:
        return fallback

    prompt = _build_info_request_prompt(missing_evidence)

    try:
        raw_text = _call_model(prompt)
    except Exception:
        raw_text = ""

    return safe_render(raw_text, fallback)


# ---------------------------------------------------------------------------
# __main__ test block — run `python explain.py` to see it work.
#
# Test 1: a normal explanation (will use the LLM if GEMINI_API_KEY is set,
#         otherwise falls back to the template — either way, it's safe).
# Test 2: force a banned word into what the "LLM" returned, to prove the
#         firewall catches it and swaps in the fallback. We do this by
#         calling safe_render() directly with a poisoned string, rather
#         than relying on the real model to misbehave on demand.
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    sample_facts = {
        "contradictions": [
            {
                "field": "monthly_income",
                "source_a": "payslip.pdf", "value_a": 70000,
                "source_b": "statement.pdf", "value_b": 45000,
                "severity": "high",
            }
        ],
        "missing_evidence": [],
    }
    sample_citations = [
        {"type": "policy", "ref": "RBI Fair Practices Code, Clause 5.2"},
        {"type": "historical_case", "ref": "Case #8271"},
    ]

    print("=== Test 1: normal explanation ===")
    explanation = generate_explanation(sample_facts, "conflicting", sample_citations)
    print(explanation)
    assert not _contains_banned_content(explanation), \
        "Firewall failed — banned content reached the output!"

    print("\n=== Test 2: firewall catches a poisoned LLM output ===")
    poisoned_text = "This applicant is likely a defaulter with a fraud score of 12%."
    fallback = _fallback_explanation(sample_facts, "conflicting", sample_citations)
    filtered = safe_render(poisoned_text, fallback)
    print("Poisoned text was:", poisoned_text)
    print("What the officer actually sees:", filtered)
    assert filtered == fallback, "Firewall should have replaced the poisoned text with the fallback"
    assert not _contains_banned_content(filtered), "Fallback itself must never contain banned content"

    print("\n=== Test 3: info request message ===")
    info_request = generate_info_request(["kyc", "address_proof"])
    print(info_request)
    assert not _contains_banned_content(info_request)

    print("\n=== Test 4: info request with nothing missing ===")
    empty_request = generate_info_request([])
    print(empty_request)

    print("\nAll assertions passed.")
