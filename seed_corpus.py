"""
seed_corpus.py — loads data/policy_corpus.json and data/historical_cases.json
into evidence.py's two ChromaDB collections. Safe to call every app start:
evidence.py's loaders use upsert(), so re-running this just refreshes the
same clause/case ids instead of duplicating them.

Run standalone with `python seed_corpus.py`, or import seed_if_needed()
from app.py to do it automatically on first launch.
"""

from __future__ import annotations
import json
import os

import evidence

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
POLICY_PATH = os.path.join(DATA_DIR, "policy_corpus.json")
CASES_PATH = os.path.join(DATA_DIR, "historical_cases.json")


def seed_if_needed() -> None:
    """Loads the corpus only if the collections are currently empty, so
    repeated Streamlit reruns don't re-embed the same text every time."""
    client = evidence._get_client()

    policy_collection = evidence._get_or_create_collection(client, evidence.POLICY_COLLECTION_NAME)
    if policy_collection.count() == 0 and os.path.exists(POLICY_PATH):
        with open(POLICY_PATH, "r", encoding="utf-8") as f:
            evidence.load_policy_corpus(client, json.load(f))

    case_collection = evidence._get_or_create_collection(client, evidence.CASE_COLLECTION_NAME)
    if case_collection.count() == 0 and os.path.exists(CASES_PATH):
        with open(CASES_PATH, "r", encoding="utf-8") as f:
            evidence.load_historical_cases(client, json.load(f))


if __name__ == "__main__":
    seed_if_needed()
    print("Corpus seeded (or already present).")
