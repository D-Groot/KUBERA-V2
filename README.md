# KUBERA v2 - Evidence-Aware Loan Decision Console

![Python](https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?style=flat&logo=streamlit&logoColor=white)
![ChromaDB](https://img.shields.io/badge/ChromaDB-FF6F00?style=flat)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat&logo=sqlite&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-4285F4?style=flat&logo=googlegemini&logoColor=white)

> A loan-officer copilot that grades the **evidence** in an applicant's file, not the applicant. KUBERA never says approve or reject. Every case resolves to exactly one of six evidence states, and the decision stays with the human.

Built for **HackRonyX 2.0** (finalist, top 41 of 250+ teams).

<!-- Add a screenshot or GIF of the Streamlit console here:
![KUBERA console](docs/console.png) -->

## The problem

Loan officers review stacks of documents (payslips, bank statements, KYC) and cross-check them by hand. That is slow and inconsistent. Handing the call to an LLM is the opposite problem: fluent, but unexplainable and unsafe for a regulated decision.

## The idea

> **Golden rule: LLMs extract and explain. Python decides.**

No model call ever assigns a trust score, an evidence state, or an outcome. Those come from plain deterministic Python in `trust.py` that you can read line by line.

An officer uploads documents. KUBERA then:

1. extracts what each document claims,
2. cross-checks the claims against each other,
3. grades how trustworthy the evidence is,
4. returns a structured, cited, explained assessment.

## The six evidence states

| State | Meaning | Trigger |
| --- | --- | --- |
| `sufficient` | Evidence complete, consistent and trustworthy | Nothing else tripped and the trust score clears the floor |
| `incomplete` | Required documents are missing | Any mandatory category absent |
| `conflicting` | Two documents disagree on a fact | `contradict.py` found a name or income mismatch |
| `questionable_quality` | Document may be tampered or low quality | `integrity.py` flagged an image |
| `needs_more_info` | Nothing missing, but evidence is thin | Completeness close to, but under, 100% |
| `cannot_conclude` | Nothing specific tripped, but overall trust is too low | Honest refusal instead of a guess |

Priority is hard-coded in `route_evidence_state()`: missing documents beat everything, a contradiction always beats a decent score, and `cannot_conclude` means "escalate this" rather than rubber-stamping a mediocre case.

## How it works

```
Upload
  -> ingest.py       format routing, text layer or OCR
  -> integrity.py    ELA tamper check, EXIF check, blur check (images and scanned PDFs only)
  -> extract.py      schema-constrained LLM extraction, regex fallback
  -> contradict.py   name matching (RapidFuzz), income cross-check, rolling Z-score anomalies
  -> evidence.py     ChromaDB retrieval of policy clauses and similar past cases (citations only)
  -> trust.py        trust score + routing to one of six states, zero LLM calls
  -> explain.py      the only module that writes prose, behind a firewall
Officer: reads the assessment, escalates, or decides
```

Three design decisions worth knowing:

- **Format decides how a file is read; the officer's tag decides what to look for.** `ingest.py` routes by extension/MIME type (a PDF tries its text layer first, then falls back to OCR). `extract.py` then uses the document-type tag to pick which Pydantic schema to fill.
- **Applicant data never goes into the vector DB.** ChromaDB holds only two static corpora (`policy_corpus.json` for bank/RBI policy clauses and `historical_cases.json` for anonymised past cases), used purely for citations such as `[RBI Fair Practices Code, Clause 6.1]`. Per-applicant data lives in SQLite, which gives exact lookups and an append-only audit trail.
- **Loan type changes what is expected.** `LOAN_REQUIREMENTS` in `app_core.py` is a per-loan-type checklist (a vehicle loan needs a vehicle quotation, a gold loan needs a valuation certificate). `run_assessment()` diffs the case against it to compute completeness and missing evidence.

## Features

- Upload, extract, assess and escalate flow with live per-stage progress
- Trust-score gauge, coloured evidence-state badge, side-by-side contradictions panel, missing-evidence checklist
- OCR for scans and photos (`pytesseract`), tamper detection via Error Level Analysis
- Cited explanations: every explanation carries policy and precedent citations
- Escalate-to-human button and a timestamped audit trail for every case
- Runs fully without an API key (deterministic fallbacks)

## Tech stack

| Layer | Technology |
| --- | --- |
| UI | Streamlit |
| Language | Python |
| Structured storage and audit log | SQLite |
| Semantic retrieval | ChromaDB, `all-MiniLM-L6-v2` (sentence-transformers) |
| LLM (extraction and prose only) | Gemini `gemini-2.5-flash`, temperature 0 |
| Parsing and OCR | PyMuPDF, pytesseract, Pillow |
| Matching | RapidFuzz |
| Validation | Pydantic |

## Project structure

```
KUBERA-V2/
|-- app.py            Streamlit UI (talks only to app_core.py)
|-- app_core.py       Orchestrator: runs every stage in order, logs each step
|-- db.py             SQLite schema and helpers
|-- ingest.py         Format detection, text/OCR routing
|-- integrity.py      ELA + EXIF + blur checks -> integrity score
|-- extract.py        LLM-constrained field extraction, regex fallback
|-- contradict.py     Deterministic name/income cross-checks
|-- evidence.py       ChromaDB retrieval over static corpora
|-- trust.py          Decision engine: trust score + six-state routing
|-- explain.py        Firewalled explanation writer
|-- seed_corpus.py    Loads data/*.json into ChromaDB
|-- evaluate.py       Labelled evaluation harness
|-- data/             policy_corpus.json, historical_cases.json
|-- requirements.txt
`-- .env.example
```

## Getting started

### Prerequisites

OCR needs the Tesseract binary, not just the pip package.

```bash
# Debian/Ubuntu
sudo apt-get update && sudo apt-get install -y tesseract-ocr
# macOS
brew install tesseract
# Windows: install from https://github.com/UB-Mannheim/tesseract/wiki and add it to PATH
```

### Install

```bash
git clone https://github.com/D-Groot/KUBERA-V2.git
cd KUBERA-V2
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

The first run downloads the `all-MiniLM-L6-v2` model (about 90 MB) once.

### Optional: Gemini key

```bash
cp .env.example .env
# add GEMINI_API_KEY (free key: https://aistudio.google.com/apikey)
```

Without a key, `extract.py` falls back to regex and `explain.py` to a deterministic template. Scores and evidence states are **identical either way**, because `trust.py` never calls an LLM.

### Run

```bash
python app_core.py        # core pipeline end to end on two synthetic documents (no UI)
streamlit run app.py      # full Decision Console
```

In the console: pick a loan type, click **New Case**, upload and tag documents, click **Run Analysis**, then read the score, state, explanation, citations and contradictions. Use **Escalate to Human Review** any time, and expand **Audit Trail** to see every step.

You can also test each module on its own: `python trust.py`, `python contradict.py`, `python integrity.py`, `python ingest.py`, `python extract.py`, `python evidence.py`, `python explain.py`, `python db.py`.

## Evaluation

```bash
python evaluate.py
```

Runs labelled synthetic cases (name-consistent, name-conflicting, income-conflicting, missing-document, thin-evidence) through the same pipeline the UI uses and prints a PASS/FAIL table of expected vs actual `evidence_state`, plus an `N/M cases resolved correctly` summary. It uses plain `.txt` documents, so it needs neither Tesseract nor an API key.

It does **not** cover `questionable_quality` (needs a real tampered image) or `cannot_conclude` (needs a genuinely borderline case); test those manually.

| To see... | Do this |
| --- | --- |
| `sufficient` | Upload every required document, all consistent |
| `incomplete` | Skip one required document category |
| `conflicting` | Upload a payslip and KYC with different names, or income that does not match bank credits |
| `questionable_quality` | Upload an image saved by an editor that writes an EXIF `Software` tag |
| `needs_more_info` | Include every category, but with thin or ambiguous claims |
| `cannot_conclude` | Upload blurry, low-resolution scans with no hard contradiction |

## Reliability and safety

- **Prose firewall.** Every LLM explanation is re-scanned for banned words (approved, rejected, fraud, suspicious, defaulter, raw percentages, "score of") before the officer sees it. If anything slips through, the whole string is discarded and replaced with a template built from the same facts.
- **The LLM can never take the system down.** Calls run at temperature 0 and are wrapped in a broad `try/except`. A missing key, quota error, timeout or network failure follows the same path: log it, fall back, continue. `extract.py` retries once with validation errors fed back before dropping to regex.
- **Everything is logged.** `audit_log` is append-only and every stage writes to it on success or failure.

## Limitations and roadmap

- Evaluation uses a small synthetic set. Extending `build_cases()` with real labelled documents is the highest-priority follow-up.
- `questionable_quality` and `cannot_conclude` still need automated test cases.
- Prototype only: not for real lending decisions. Policy and case corpora are illustrative.

## Author

**Vemula Shiva Kumar** - [LinkedIn](https://www.linkedin.com/in/vemula-shiva-kumar-a37643311) - [GitHub](https://github.com/D-Groot)
