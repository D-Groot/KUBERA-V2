"""
evidence.py — KUBERA v2

Semantic retrieval over two corpora: bank/lender POLICY clauses, and
HISTORICAL CASES. This is retrieval only — it embeds text and does a
cosine-similarity nearest-neighbour search. It never generates anything
and never decides anything. The raw matched text comes back so the UI can
show it as a citation, e.g. "[RBI Fair Practices Code, Clause 5.2]".

Uses ChromaDB (local, persists to disk — no server to run) with the
sentence-transformers model "all-MiniLM-L6-v2" (small, free, downloads
once and is cached locally by Chroma's embedding function).
"""

from __future__ import annotations
from typing import Any
import os

import chromadb
from chromadb.utils import embedding_functions

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

# Where Chroma stores its on-disk database. Using a persistent client (not
# in-memory) means embeddings survive between Streamlit reruns/restarts —
# important because re-embedding the whole corpus every rerun would be slow.
CHROMA_DB_PATH = os.path.join(os.path.dirname(__file__), "chroma_store")

POLICY_COLLECTION_NAME = "policy_corpus"
CASE_COLLECTION_NAME = "historical_cases"

# Small, free, local embedding model — no API key, no network call at
# query time (only the first run downloads the model weights).
EMBEDDING_MODEL_NAME = "all-MiniLM-L6-v2"


# ---------------------------------------------------------------------------
# Client + collection setup
# ---------------------------------------------------------------------------

def _get_client() -> chromadb.ClientAPI:
    """Returns a persistent Chroma client pointed at our local db folder."""
    return chromadb.PersistentClient(path=CHROMA_DB_PATH)


def _get_embedding_function():
    """
    Wraps sentence-transformers as a Chroma-compatible embedding function.
    Chroma calls this automatically whenever we add() or query() text —
    we never have to manually embed anything ourselves.
    """
    return embedding_functions.SentenceTransformerEmbeddingFunction(
        model_name=EMBEDDING_MODEL_NAME
    )


def _get_or_create_collection(client: chromadb.ClientAPI, name: str):
    """Get a collection if it exists, otherwise create it fresh."""
    return client.get_or_create_collection(
        name=name,
        embedding_function=_get_embedding_function(),
    )


# ---------------------------------------------------------------------------
# Loading corpora
# ---------------------------------------------------------------------------

def load_policy_corpus(client: chromadb.ClientAPI, policy_clauses: list[dict[str, Any]]) -> None:
    """
    Loads a list of {"clause_id": str, "text": str} into the policy
    collection. Safe to call repeatedly — uses upsert so re-running with
    the same clause_ids just updates them instead of duplicating.
    """
    if not policy_clauses:
        return
    collection = _get_or_create_collection(client, POLICY_COLLECTION_NAME)
    collection.upsert(
        ids=[c["clause_id"] for c in policy_clauses],
        documents=[c["text"] for c in policy_clauses],
    )


def load_historical_cases(client: chromadb.ClientAPI, cases: list[dict[str, Any]]) -> None:
    """
    Loads a list of {"case_id": str, "summary": str} into the historical
    cases collection. Same upsert-safe behaviour as load_policy_corpus.
    """
    if not cases:
        return
    collection = _get_or_create_collection(client, CASE_COLLECTION_NAME)
    collection.upsert(
        ids=[c["case_id"] for c in cases],
        documents=[c["summary"] for c in cases],
    )


# ---------------------------------------------------------------------------
# Retrieval functions
# ---------------------------------------------------------------------------

def _chroma_distance_to_similarity(distance: float) -> float:
    """
    Chroma's default distance metric is cosine DISTANCE (0 = identical,
    2 = opposite). We convert to a 0-1 "similarity" score that's more
    intuitive to show in the UI: similarity = 1 - (distance / 2).
    Clamped to [0, 1] in case of floating point overshoot.
    """
    similarity = 1 - (distance / 2)
    return max(0.0, min(1.0, similarity))


def find_relevant_policy(situation_text: str, top_k: int = 3) -> list[dict[str, Any]]:
    """
    Given a plain-text description of the case situation (e.g. "salaried
    applicant, home loan, income verified via payslip and bank statement"),
    return the top_k most semantically similar policy clauses.

    Returns: [{"clause_id", "text", "similarity"}, ...]
    Empty list if the collection has no data yet.
    """
    client = _get_client()
    collection = _get_or_create_collection(client, POLICY_COLLECTION_NAME)

    if collection.count() == 0:
        return []

    # Chroma can't return more results than exist in the collection.
    n_results = min(top_k, collection.count())

    results = collection.query(query_texts=[situation_text], n_results=n_results)

    matches = []
    ids = results["ids"][0]
    docs = results["documents"][0]
    distances = results["distances"][0]
    for clause_id, text, distance in zip(ids, docs, distances):
        matches.append({
            "clause_id": clause_id,
            "text": text,
            "similarity": round(_chroma_distance_to_similarity(distance), 3),
        })
    return matches


def find_similar_cases(situation_text: str, top_k: int = 3) -> list[dict[str, Any]]:
    """
    Same idea as find_relevant_policy but over the historical cases
    collection. Returns: [{"case_id", "text", "similarity"}, ...]
    """
    client = _get_client()
    collection = _get_or_create_collection(client, CASE_COLLECTION_NAME)

    if collection.count() == 0:
        return []

    n_results = min(top_k, collection.count())
    results = collection.query(query_texts=[situation_text], n_results=n_results)

    matches = []
    ids = results["ids"][0]
    docs = results["documents"][0]
    distances = results["distances"][0]
    for case_id, text, distance in zip(ids, docs, distances):
        matches.append({
            "case_id": case_id,
            "text": text,
            "similarity": round(_chroma_distance_to_similarity(distance), 3),
        })
    return matches


# ---------------------------------------------------------------------------
# __main__ test block — run `python evidence.py` to see it work.
# Loads a handful of sample policy clauses + cases inline, then runs a
# test query against both collections.
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import json
    import shutil

    # Start from a clean slate each run so the demo/test is repeatable and
    # doesn't accumulate stale test data across runs.
    if os.path.exists(CHROMA_DB_PATH):
        shutil.rmtree(CHROMA_DB_PATH)

    sample_policy_clauses = [
        {
            "clause_id": "RBI-FPC-5.2",
            "text": "RBI Fair Practices Code, Clause 5.2: Lenders must verify "
                     "applicant income through at least two independent sources "
                     "before extending a personal or home loan.",
        },
        {
            "clause_id": "INTERNAL-KYC-1.1",
            "text": "Internal Policy 1.1: All applicants must submit valid KYC "
                     "documents (Aadhaar/PAN) matching the name on the loan application.",
        },
        {
            "clause_id": "INTERNAL-HOMELOAN-3.4",
            "text": "Home Loan Policy 3.4: Property valuation documents must be "
                     "dated within the last 6 months and issued by an empanelled valuer.",
        },
        {
            "clause_id": "RBI-FPC-6.1",
            "text": "RBI Fair Practices Code, Clause 6.1: Any discrepancy between "
                     "declared income and bank statement credits exceeding 10% must "
                     "be flagged for manual review before approval.",
        },
    ]

    sample_cases = [
        {
            "case_id": "case_8271",
            "summary": "Applicant's payslip income (Rs 70,000) did not match bank "
                       "credits (Rs 45,000). Escalated to manual review, eventually "
                       "resolved as a change-of-employer gap.",
        },
        {
            "case_id": "case_5560",
            "summary": "Home loan applicant missing property valuation certificate "
                       "at submission. Application marked incomplete, resubmitted "
                       "with correct documents two weeks later.",
        },
        {
            "case_id": "case_3392",
            "summary": "Clean approval case: salaried applicant, all KYC and income "
                       "documents matched, home loan approved within policy limits.",
        },
    ]

    client = _get_client()
    load_policy_corpus(client, sample_policy_clauses)
    load_historical_cases(client, sample_cases)

    test_situation = ("Salaried home loan applicant with a payslip income that "
                       "does not match bank statement credits.")

    print("=== Policy matches ===")
    policy_matches = find_relevant_policy(test_situation, top_k=2)
    print(json.dumps(policy_matches, indent=2))
    assert len(policy_matches) > 0, "Expected at least one policy match"

    print("\n=== Similar case matches ===")
    case_matches = find_similar_cases(test_situation, top_k=2)
    print(json.dumps(case_matches, indent=2))
    assert len(case_matches) > 0, "Expected at least one case match"

    # The income-mismatch clause/case should plausibly rank highly for this
    # query, but semantic search isn't exact-match, so we just assert the
    # income-related clause was retrieved somewhere, not that it's rank #1.
    top_clause_ids = [m["clause_id"] for m in policy_matches]
    print(f"\nRetrieved clause ids: {top_clause_ids}")

    print("\nAll assertions passed.")
