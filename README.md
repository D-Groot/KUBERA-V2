# KUBERA v2 — Evidence-Aware Loan Decision Console

KUBERA is a loan-officer copilot, not a chatbot and not an approve/reject
engine. An officer uploads an applicant's documents; KUBERA extracts what
they claim, cross-checks the claims against each other, grades how
trustworthy the *evidence* is, and hands the officer a structured,
explained, cited assessment. **KUBERA never says approve or reject.** It
always resolves to exactly one of six evidence states and leaves the
decision to the human.

> **GOLDEN RULE**, enforced everywhere in this codebase: LLMs extract and
> explain. Python decides. No model call ever assigns a trust score, an
> evidence state, or an approve/reject outcome — every one of those comes
> out of plain deterministic Python (`trust.py`) that you can read out
> loud to a judge.

---

## 1. What "done" looks like, in two stages

This README (and the code) is built the way you asked: a basic version
first, then the final product on top of it. Both stages are the *same
codebase* — nothing here is mocked or swapped out later.

### Stage 1 — Basic working version (get this running first)

- `db.py` + `app_core.py` orchestration, wired to **stub-free** real
  modules for every pipeline step.
- Upload → extract → assess → decide, on plain `.txt`/`.csv`/`.json`
  files (no OCR, no tamper detection needed — proves the pipeline shape
  end-to-end fastest).
- `GEMINI_API_KEY` unset is fine at this stage: `extract.py` falls back
  to regex extraction, `explain.py` falls back to a deterministic
  template. You still get real evidence states out of real trust-scoring
  logic — you just don't get LLM-phrased prose yet.
- Run it: `python app_core.py` (the `__main__` block runs the whole
  pipeline on two synthetic documents and prints every stage).

### Stage 2 — Final product

- Full file-format coverage: scanned PDFs and photos go through OCR
  (`pytesseract`) and Error Level Analysis tamper detection (`integrity.py`).
- LLM-constrained field extraction (`extract.py`) and LLM-phrased,
  firewalled explanations (`explain.py`), both gated behind `GEMINI_API_KEY`.
- Semantic policy/case retrieval (`evidence.py` + ChromaDB) so every
  explanation carries real citations, not just structured facts.
- The full Streamlit Decision Console (`app.py`): live per-stage progress,
  a trust-score gauge, a colored evidence-state badge, a contradictions
  panel, a missing-evidence checklist, an escalate-to-human button, and a
  timestamped audit trail.

Run it: `streamlit run app.py`.

---

## 2. How the system answers your three "how does it know…" questions

### "How does the system know which algorithm to run on a file?"

**By file *format*, never by what the officer says the file is.** This is
a deliberate two-step split, both steps deterministic:

1. **`ingest.py`** looks only at the file's extension/MIME type — `.pdf`,
   `.png`/`.jpg`, `.docx`, `.json`/`.csv`/`.txt` — and routes to the
   matching extractor. A PDF tries its embedded text layer first
   (`PyMuPDF`); if that comes back near-empty (a scanned PDF in a PDF
   wrapper), it automatically falls back to OCR page-by-page. A raw
   image always goes straight to OCR — it has no text layer to try.
   Only images and OCR'd (scanned) PDFs also get routed into
   `integrity.py`'s tamper checks — a `.json` file can't be "photoshopped,"
   so it never wastes time on image checks.
2. **`extract.py`** is the step where the officer's `document_type` tag
   (payslip, bank_statement, kyc…) finally matters — it picks *which
   Pydantic field schema* to ask the LLM to fill in from the text that
   step 1 already produced. Format decides *how to read the file*; the
   officer's tag decides *which facts to look for once it's readable*.

### "How does the system know what to store in the vector DB, and why?"

**Nothing about an individual applicant's documents ever goes into the
vector DB.** ChromaDB (`evidence.py`) only stores two static corpora, both
loaded once at startup from `data/`:

- `policy_corpus.json` — bank/RBI policy clauses.
- `historical_cases.json` — anonymised summaries of past cases.

Everything applicant-specific — raw text, extracted claims, contradictions,
integrity results — goes into **SQLite** (`db.py`), because it's exact,
structured, per-case data that needs exact lookups and an audit trail, not
fuzzy similarity search. The vector DB is used the other way around: once
a case's situation is summarised in one sentence (loan type + documents +
contradiction count), `find_relevant_policy()` and `find_similar_cases()`
do a cosine-similarity search over the *static* corpora to pull back the
clauses and precedent cases most relevant to *this* case, purely for
**citation** in the final explanation — e.g. `[RBI Fair Practices Code,
Clause 6.1]`. It's retrieval only; nothing is generated or decided there.

### "How does a different loan type change the pipeline?"

Correct — you had this right. `app_core.LOAN_REQUIREMENTS` is a
per-loan-type checklist of mandatory document categories (e.g. a vehicle
loan needs `vehicle_quotation`, a gold loan needs
`gold_valuation_certificate`, neither of which a personal loan requires).
`run_assessment()` diffs the documents actually on the case against that
loan type's checklist to compute `evidence_completeness` and
`missing_evidence` — so yes, selecting "vehicle loan" up front genuinely
changes which evidence the rest of the pipeline expects and grades against,
before a single document is even looked at.

---

## 3. The six evidence states

| State | Meaning | Trigger (see `trust.py::route_evidence_state`) |
|---|---|---|
| `sufficient` | Evidence complete, consistent, and trustworthy | nothing else tripped, and `trust_score` clears the floor |
| `incomplete` | Required documents are missing | any mandatory category absent |
| `conflicting` | Two documents disagree on a fact | `contradict.py` found a name or income mismatch |
| `questionable_quality` | Document(s) may be tampered/low quality | `integrity.py` flagged an image |
| `needs_more_info` | Nothing missing, but evidence is thin | completeness is close to, but under, 100% |
| `cannot_conclude` | Nothing specific tripped, but the overall trust score is too low to say "sufficient" | honest refusal rather than a guess |

Priority order matters and is hard-coded in `route_evidence_state()`:
missing documents beat everything (you can't assess evidence you don't
have), a contradiction always beats a decent score, and `cannot_conclude`
is the system's way of saying "I don't have enough confidence, escalate
this" instead of rubber-stamping a mediocre case as fine.

---

## 4. Architecture — one file per responsibility

```
kubera/
├── app.py            Streamlit UI. Talks ONLY to app_core.py.
├── app_core.py        Orchestrator. Calls every module below, in order,
│                       logs each step to audit_log, never lets a single
│                       module's failure crash the officer's screen.
├── db.py               SQLite schema + helpers (cases, documents,
│                       extracted_claims, decisions, audit_log).
├── ingest.py           Format detection + text/OCR extraction routing.
├── integrity.py        ELA tamper detection + EXIF check + blur check,
│                       combined into one integrity_score.
├── extract.py          LLM-constrained field extraction, validated
│                       against the source text, regex fallback.
├── contradict.py       Deterministic name-matching (RapidFuzz) +
│                       income cross-check + rolling Z-score anomaly
│                       detection. No LLM.
├── evidence.py         ChromaDB semantic retrieval over the static
│                       policy/case corpora. Retrieval only.
├── trust.py            THE decision engine. Zero LLM calls. Computes
│                       trust_score and routes to one of 6 states.
├── explain.py          The ONLY module allowed to write prose. Firewalled:
│                       every LLM output is re-scanned before the officer
│                       ever sees it; a banned word swaps in a
│                       deterministic fallback built straight from facts.
├── seed_corpus.py      Loads data/*.json into ChromaDB once at startup.
├── evaluate.py          Labeled evaluation harness — runs synthetic
│                       cases end-to-end and prints expected-vs-actual
│                       evidence_state as a PASS/FAIL table (§5.6).
├── data/
│   ├── policy_corpus.json
│   └── historical_cases.json
├── requirements.txt
├── .env.example
└── README.md            (this file)
```

**Call order** (`app_core.py`, matching the Streamlit UI's buttons):

```
create_case(loan_type)                       -> case_id
add_document(case_id, file_path, doc_type)    -> per uploaded file
run_extraction(case_id)                       -> extract.py on every doc
run_assessment(case_id)                       -> contradict.py + evidence.py + trust.py
get_decision(case_id)                         -> + explain.py, saves & returns the final payload
escalate_case(case_id)                        -> manual officer override
get_audit_trail(case_id)                      -> full timestamped log
```

Every stage is wrapped in try/except and logged to `audit_log` regardless
of success or failure — a module raising an exception degrades the case
(e.g. to `cannot_conclude`) instead of crashing the UI, because this runs
live in front of judges.

---

## 5. Setup & running instructions

### 5.1 System prerequisites (OCR needs a real binary, not just a pip package)

```bash
# Debian/Ubuntu
sudo apt-get update && sudo apt-get install -y tesseract-ocr

# macOS
brew install tesseract

# Windows: install from https://github.com/UB-Mannheim/tesseract/wiki
# and make sure tesseract.exe is on your PATH.
```

### 5.2 Python environment

```bash
cd kubera
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

The first run of `evidence.py` (or `app.py`) downloads the
`all-MiniLM-L6-v2` sentence-transformers model (~90 MB) once; it's cached
locally after that, no network needed on later runs.

### 5.3 (Optional but recommended) Gemini API key

```bash
cp .env.example .env
# edit .env and paste a free key from https://aistudio.google.com/apikey
export GEMINI_API_KEY="your-key-here"     # or `source .env` if you export it there
```

Without a key, KUBERA still runs completely — `extract.py` and
`explain.py` both fall back to deterministic, non-LLM behaviour. The
decision engine (`trust.py`) never calls an LLM either way, so evidence
states and trust scores are identical with or without a key; only the
prose explanation and the constrained-extraction fallback change.

### 5.4 Stage 1 — verify the core pipeline standalone (no UI)

Run each module's own test block, in order, so you can see each stage
work in isolation before trusting the wired-together app:

```bash
python trust.py       # deterministic decision engine — 4 scenarios, all asserted
python contradict.py  # name/income cross-checking — asserts a mismatch is caught
python integrity.py   # ELA tamper detection on a sample image
python ingest.py      # format routing — runs on a synthetic .txt if no path given
python extract.py     # LLM-constrained extraction (or regex fallback without a key)
python evidence.py    # loads sample corpus, runs a semantic query
python explain.py     # firewalled explanation — proves the fallback trips on a banned word
python db.py           # creates kubera.db, prints the table list
python app_core.py    # full pipeline end-to-end on 2 synthetic documents
```

### 5.5 Stage 2 — run the full Decision Console

```bash
streamlit run app.py
```

Then, in the browser tab that opens:

1. **Sidebar:** pick a loan type, click **New Case**.
2. **Main panel:** upload the applicant's files, tag each one with its
   document type, click **Attach documents to case**.
3. Click **Run Analysis** and watch the live per-stage status.
4. Read the trust score, the colored evidence-state badge, the
   explanation, the citations, any contradictions side-by-side, and any
   missing-evidence checklist.
5. Use **Escalate to Human Review** any time an officer wants a second
   set of eyes regardless of what KUBERA concluded.
6. Expand **Audit Trail** to see every step, timestamped, exactly as it
   ran — this is also what you'd show a judge to prove nothing is mocked.

### 5.6 Evaluating the system (labeled test cases, expected vs. actual)

```bash
python evaluate.py
```

This runs a small set of **labeled** synthetic cases (name-consistent,
name-conflicting, income-conflicting, missing-document, thin-evidence)
through the exact same `app_core.py` pipeline `app.py` uses, and prints a
PASS/FAIL table of expected vs. actual `evidence_state`, plus a
`N/M cases resolved correctly` summary line — the concrete evaluation
evidence a judge will ask for. It's dependency-free (plain `.txt`
documents) so it runs identically with or without `tesseract` or a
`GEMINI_API_KEY`. It does **not** cover `questionable_quality` (needs a
real tampered image) or `cannot_conclude` (needs a genuinely borderline
case) — exercise those manually per §5.7 below. Extend `build_cases()` in
`evaluate.py` with real labeled documents as you collect them; this is
the single highest-priority follow-up called out in the judge's report.

### 5.7 Trying the six evidence states yourself

| Want to see... | Do this |
|---|---|
| `sufficient` | Upload one of every required document for the loan type, all with consistent names/numbers |
| `incomplete` | Skip one required document category |
| `conflicting` | Upload a payslip and a KYC doc with different applicant names, or a payslip income that doesn't match bank credits |
| `questionable_quality` | Upload a screenshot or an image edited in an editor that writes an EXIF `Software` tag (Photoshop/GIMP/etc.) |
| `needs_more_info` | Have every required category present but only barely (e.g. thin/ambiguous claims) |
| `cannot_conclude` | Upload low-resolution/blurry scans with no hard contradiction — score dips below the floor with no single smoking gun |

---

## 6. Design notes worth knowing before you demo this

- **No bias, no black box.** `trust.py` contains zero LLM calls and every
  weight/threshold is a named constant with a comment explaining why it's
  set where it is — read it out loud, it's the whole pitch.
- **The firewall in `explain.py` never trusts the prompt to have worked.**
  Every LLM-generated explanation is re-scanned for banned words
  (approved/rejected/fraud/suspicious/defaulter/a raw %/"score of") before
  the officer ever sees it. If anything slips through, the *entire* string
  is discarded (not patched) and replaced with a template built directly
  from the same facts dict, with zero LLM involvement.
  ```bash
  python explain.py   # Test 2 in the __main__ block proves this live
  ```
- **Nothing here is mock data.** Every run reads real uploaded files
  through real OCR/parsing, computes real ELA pixel diffs, runs a real
  RapidFuzz comparison, and a real cosine-similarity search — the only
  thing gated behind an API key is LLM prose/extraction, and even that
  degrades to a deterministic fallback rather than mocking anything.
- **Everything is logged.** `audit_log` is append-only and every pipeline
  stage writes to it whether it succeeds or fails, so `get_audit_trail()`
  always reflects exactly what really happened for a given case.
- **The LLM can never take the whole system down with it.** Both
  `extract.py` and `explain.py` call Gemini at `temperature=0` (the
  least creative, most deterministic setting — appropriate here because
  these are extraction/summarization tasks, not creative ones, and we
  want the same input to produce the same output every time) using the
  small, fast `gemini-2.5-flash` model, which is enough for
  constrained-field extraction and short grounded prose. Every call is
  wrapped in `try/except Exception` — not a narrow exception type — so a
  missing key, an expired/invalid key, a network failure, a timeout, a
  rate limit, **or an out-of-credits/quota error** all hit the exact same
  path: log it, fall back, keep going. There is no code path in which an
  LLM failure raises up to the UI or halts a case. Three fallback layers,
  from best to worst case:
  1. **Key present, call succeeds, output passes the firewall** → full
     LLM-phrased extraction/explanation (best case).
  2. **Key present, call fails or the model's own JSON validation fails**
     → `extract.py` retries once with the validation errors fed back to
     the model, then gives up and drops to regex extraction; `explain.py`
     drops straight to its deterministic, fact-templated fallback text.
  3. **No key at all** (`GEMINI_API_KEY` unset — the default in
     `.env.example`) → the LLM is never called in the first place; both
     modules run their deterministic fallback from the start.
  In every one of these three cases, `trust.py`'s trust score and
  evidence-state routing are **identical**, because `trust.py` never
  calls an LLM at all — see the golden rule at the top of this file. The
  only thing that changes is whether the explanation reads as fluent
  prose or a filled-in template. Try it yourself: unset
  `GEMINI_API_KEY`, or set it to an obviously invalid string, and re-run
  `python evaluate.py` or `streamlit run app.py` — the evidence states
  and scores won't move.
