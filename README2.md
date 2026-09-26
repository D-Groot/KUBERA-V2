# README2 — Understanding KUBERA from the Ground Up

**KUBERA** — *Knowledge-driven Uncertainty, Bias & Evidence-based Reasoning
Architecture* — is a decision-support tool for loan officers. This document
is the "explain it to a smart newcomer" companion to `README.md` (which is
the "how do I run/test/evaluate it" reference). Read this one if you want
to actually *understand* what the system does, why it's built the way it
is, and what every piece of jargon in the codebase means. No prior
knowledge of loan processing or AI engineering is assumed.

---

## 1. The one-paragraph version

A loan officer uploads an applicant's documents (payslip, bank statement,
ID proof, etc.). KUBERA reads them, checks whether the documents agree
with each other and whether they look tampered, grades how much it should
trust the overall evidence, and explains its reasoning in plain English
with citations — but it **never tells the officer to approve or reject the
loan**. It sorts every case into one of six honest, specific labels (see
§4) and lets a human make the actual credit decision. Think of it as a
very thorough, very fast paralegal who reads the file for you and flags
what's odd — not a judge.

---

## 2. Why this exists (the problem it solves)

Loan officers manually cross-check documents today: does the name on the
payslip match the ID? Does the claimed income roughly match what actually
lands in the bank account? Does this photo of a payslip look edited? This
is slow, inconsistent between officers, and easy to miss things in when
you're processing dozens of cases. KUBERA automates the *checking and
summarizing* work — not the *judgment* work — so the officer spends their
time on the decision itself, with a clear, evidenced, written case in
front of them instead of a stack of files.

## 3. The core design principle — "the golden rule"

Every technical decision in this codebase traces back to one sentence:

> **LLMs extract and explain. Python decides.**

An LLM (large language model — the AI model that reads text and produces
text, in this case Google's Gemini) is good at *reading* messy human
documents and *phrasing* an explanation in fluent English. It is **not**
used, anywhere in this system, to decide whether a case is trustworthy.
That decision — the actual scoring and routing — is done by ordinary,
readable Python code (`trust.py`) with named constants and comments
explaining every threshold. Why this matters:

- **Auditability.** You can read `trust.py` top to bottom and know
  exactly why a case got the label it got. You cannot do this with an
  LLM's internal reasoning.
- **Consistency.** The same inputs always produce the same trust score.
  LLMs, even at their most deterministic settings, are not guaranteed to
  be perfectly reproducible; plain Python is.
- **No hidden bias from the model.** An LLM might have learned subtle,
  undesirable correlations from its training data (e.g. between a name's
  likely origin and perceived trustworthiness). Keeping the actual
  scoring in transparent, inspectable code means there's no black box
  where that kind of bias could hide undetected.
- **Regulatory comfort.** Financial decision-support tools increasingly
  need to explain *why* a system said what it said, in terms a regulator
  or auditor can follow. "It's a weighted formula in this file, here are
  the weights" is a much easier conversation than "the model decided."

## 4. The six evidence states — what KUBERA actually outputs

KUBERA never says "approve" or "reject." Every case resolves to exactly
one of these:

| State | Plain-English meaning |
|---|---|
| **sufficient** | The evidence is complete, the documents agree with each other, and nothing looks off. The officer has what they need to make a call. |
| **incomplete** | A required document category is just missing — e.g. no bank statement was uploaded for a loan type that requires one. |
| **conflicting** | Two documents disagree on a fact that matters — most commonly, the applicant's name spelled differently across documents, or a claimed income that doesn't roughly match the bank statement. |
| **questionable_quality** | A document — usually an image or scanned photo — shows signs of digital editing or is too low-quality to trust (blurry, tampered EXIF metadata, visible pixel-level tampering). |
| **needs_more_info** | Nothing is technically missing, but what's there is thin or vague — the officer should ask a specific follow-up question rather than proceed on faith. |
| **cannot_conclude** | Nothing specific tripped an individual check, but the overall picture is weak enough that KUBERA would rather say "I'm not confident" than quietly wave the case through. This is a deliberate refusal, not a bug. |

The order these are checked in matters and is fixed in code (see
`trust.py::route_evidence_state`): missing documents are checked first
(you can't assess evidence you don't have), a contradiction always beats
an otherwise-decent score, and `cannot_conclude` only fires when nothing
more specific already explained the low confidence.

## 5. How a document moves through the system, step by step

```
Upload → Format detection → Text extraction (+ tamper check) →
Field extraction → Cross-checking → Trust scoring → Explanation → Officer
```

1. **Format detection (`ingest.py`).** The system looks at the file
   itself — its extension and content — not at what the officer *says*
   it is, to decide how to read it. A PDF is tried as native text first;
   if that comes back empty (meaning it's actually a scanned image
   wrapped in a PDF), the system automatically falls back to OCR
   (Optical Character Recognition — turning a picture of text into
   actual text a computer can read, via the `pytesseract` library). A
   photo always goes straight to OCR.

2. **Tamper detection (`integrity.py`), images and scans only.** This
   runs three independent checks and combines them into one score:
   - **ELA (Error Level Analysis).** Re-saves the image at a known
     compression quality and diffs it against the original. Regions that
     were edited after the original save tend to "light up" differently
     under this diff than untouched regions — because they carry a
     different compression history. This produces a visual diff image
     (`ela_image_path`) that the UI can show side-by-side with the
     original.
   - **EXIF check.** Looks at the image's embedded metadata for signs it
     passed through editing software (e.g. a `Software: Photoshop` tag).
   - **Blur/clarity check.** Flags images too low-resolution or blurry
     to trust the content of, separate from tampering.

3. **Field extraction (`extract.py`).** This is where the *officer's*
   tag for the document (payslip, KYC, bank statement…) matters — it
   picks which structured "schema" (a strict list of expected fields,
   defined with **Pydantic** — a Python library for validating that data
   matches an exact shape) to fill in from the document's text. The LLM
   is asked to fill in *only* those fields, in forced JSON output, at
   temperature 0 (see §7 for what that means). Every extracted value is
   then checked against the source text — if the LLM claims a fact that
   isn't actually findable in the document, that's a red flag, not a
   trusted extraction.

4. **Cross-checking (`contradict.py`), zero LLM calls.** Compares fields
   across documents using deterministic logic: fuzzy string matching
   (via `rapidfuzz`, a library for scoring how similar two strings are,
   tolerant of small differences like a middle initial) for names, and
   percentage-variance comparison for income figures.

5. **Trust scoring and routing (`trust.py`), zero LLM calls.** Combines
   everything above — completeness, contradictions, integrity score —
   into a numeric trust score (0–100) and routes to one of the six
   states in §4, following fixed, commented rules.

6. **Explanation (`explain.py`).** Only *after* the state is already
   decided does an LLM get involved again — this time just to phrase the
   already-decided facts as readable prose, with citations. See §8 for
   the safety net around this step.

## 6. Where the two databases fit in, and why there are two

- **SQLite (`db.py`)** — a lightweight, file-based relational database —
  stores everything about an individual case: the case itself, its
  documents, the extracted claims, the final decision, and a full
  timestamped audit log. This is *exact* data: you need to look up "case
  #4821's documents," not "documents similar to case #4821's."
- **ChromaDB (`evidence.py`)** — a vector database, meaning it stores
  text as numeric representations ("embeddings") that capture *meaning*,
  so you can search by "what's semantically similar to this," not just
  exact keyword match — stores exactly two static reference collections,
  loaded once at startup: bank/regulatory policy clauses, and anonymised
  summaries of past cases. **No applicant's personal documents ever go
  into this database.** It's used purely to pull back the most relevant
  policy clause or precedent to *cite* in the final explanation.

## 7. What "temperature=0" means, and why it's set that way here

When an LLM generates text, it doesn't pick the single most likely next
word every time by default — "temperature" controls how much randomness
it injects. Temperature 0 means: always pick the most likely output,
every time, for the same input. That makes the model's behavior as
close to deterministic and repeatable as an LLM can get. KUBERA sets
temperature to 0 everywhere it calls an LLM, because both of its LLM use
cases — pulling specific fields out of a document, and phrasing an
already-decided set of facts as prose — are tasks where you want
*faithful, consistent, boring* output, not creative variation. Creative
writing wants a higher temperature; auditable financial software does
not.

## 8. The "output firewall" — why an LLM's words are never trusted blindly

`explain.py` is the *only* module allowed to produce free-form prose, and
even it doesn't trust its own LLM output at face value. Every piece of
text an LLM generates is re-scanned before an officer ever sees it,
looking for banned words the explanation should never use on its own
authority (things like "approved," "rejected," "fraud," "suspicious,"
"defaulter," or an invented raw percentage/score that didn't come from
`trust.py`). If any of these slip through, the **entire string is thrown
away** — not edited or patched, because patching around a bad word could
leave the surrounding sentence still implying the wrong thing — and
replaced with a deterministic, template-based explanation built directly
from the same underlying facts dict, with zero LLM involvement. This
means the worst an LLM can do to the officer-facing text is make it
sound a little more robotic; it cannot make the system say something it
shouldn't.

## 9. What happens if the AI breaks, times out, or runs out of credits

This is a common real-world failure mode for any product that depends on
a paid third-party API, so it's worth being explicit about. Short answer:
**nothing breaks.** Longer answer, and the reasoning behind it, is in
`README.md`'s "LLM can never take the whole system down with it" section
— the short version is that every LLM call is wrapped in a broad
exception handler, so a missing key, invalid key, network failure,
timeout, rate limit, or out-of-credits error are all treated identically:
log it, fall back to deterministic behavior, keep the case moving. The
trust score and evidence state — the actual decision-support output —
never depend on the LLM succeeding at all, by design (see §3, the golden
rule). Only the fluency of the written explanation changes.

## 10. Glossary of technical terms used in this codebase

| Term | Plain-English meaning |
|---|---|
| **LLM** | Large Language Model — an AI model (here, Google's Gemini) that reads and generates text. |
| **Temperature** | A setting controlling how random/creative an LLM's output is; 0 = as deterministic as possible. |
| **OCR** | Optical Character Recognition — converting a picture of text (a scan or photo) into actual machine-readable text. |
| **ELA (Error Level Analysis)** | An image-forensics technique that highlights regions of an image likely to have been edited, by diffing it against a re-compressed copy of itself. |
| **EXIF** | Metadata embedded in an image file (camera model, software used, timestamps) that can hint at whether it's been edited. |
| **Pydantic** | A Python library for defining the exact "shape" data must have (which fields, which types) and validating that data against it — used here to constrain what the LLM is allowed to extract. |
| **Vector database / embeddings** | A way of storing text as numbers that capture meaning, so you can search "what's similar to this" rather than only exact keyword matches. ChromaDB is the vector database used here. |
| **RapidFuzz** | A Python library for fuzzy string matching — scoring how similar two strings are even if they're not identical (e.g. "Priya Sharma" vs. "Priya S. Sharma"). |
| **Firewall (in this codebase's usage)** | Not a network firewall — a content-safety filter that re-scans LLM-generated text for banned words/claims before showing it to a user, discarding and replacing the whole output if anything trips it. |
| **Golden rule** | This project's core constraint: LLMs may extract and explain; only plain Python code may decide a trust score or evidence state. |
| **Trust score** | A 0–100 number, computed entirely in `trust.py` with no LLM involvement, summarizing how much confidence the evidence supports. |
| **Evidence state** | One of the six fixed labels in §4 — the system's actual output; never an approve/reject verdict. |
| **Audit trail** | An append-only, timestamped log of every step the system took for a case, kept regardless of whether each step succeeded or failed. |
| **Regex fallback** | When the LLM is unavailable, a simpler pattern-matching approach (regular expressions) pulls out what it safely can, instead of leaving fields empty. |

## 11. What KUBERA is *not*

- It is **not** a chatbot — there's no open-ended conversation with an
  applicant or officer; it processes a fixed pipeline and returns a
  structured result.
- It is **not** a credit-scoring or approve/reject engine — it never
  outputs those words, and the codebase deliberately keeps that decision
  out of scope.
- It is **not** dependent on the LLM being available — see §9. The
  deterministic core is the product; the LLM prose is a convenience on
  top of it.
- It does **not** store or retrieve applicant-specific data through the
  vector database — see §6.

## 12. Where to go next

- **`README.md`** — setup, running the app, the module-by-module
  architecture table, and `evaluate.py` instructions for running the
  labeled test cases and reading a PASS/FAIL evaluation table.
- **`trust.py`** — the actual decision logic, meant to be read top to
  bottom; every constant has a comment explaining its value.
- **`explain.py`**'s `__main__` block — runs a live demonstration of the
  output firewall catching and replacing a deliberately "poisoned" LLM
  response.
