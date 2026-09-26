"""
ingest.py — KUBERA v2

Given an uploaded file's path plus the document_type the officer tagged
it with (payslip, bank_statement, kyc, ...), figure out what KIND of
file it physically is and run the right raw-text extraction for that
format. This module answers your question #2 — "how does the system
know which algorithm to run?" — with a two-step routing rule, not a
guess:

  Step 1 (deterministic, by file extension/MIME — this module):
      .pdf        -> try the PDF's embedded text layer first (PyMuPDF)
      .pdf (scan) -> if the text layer is empty/near-empty, fall back to OCR
      .png/.jpg   -> straight to OCR (images have no text layer at all)
      .docx       -> python-docx paragraph/table extraction
      .json/.csv/.txt -> direct parse, no OCR needed

  Step 2 (also deterministic — integrity.py, called from here for images
      and scanned PDFs only): ELA tamper check, EXIF check, blur check.
      A JSON/CSV/text file can't be "photoshopped" in the ELA sense, so
      we don't waste time running image checks on it.

The officer's document_type tag (payslip vs bank_statement vs kyc) is
NOT used to choose the extraction method here — that's a red herring,
because "how do I read this file" only depends on its *format*, not
what it claims to be about. document_type matters two steps later, in
extract.py, which picks the right *field schema* to pull out of the
text once we already have it.
"""

from __future__ import annotations
from typing import Any
import io
import json
import os
import uuid

import fitz  # PyMuPDF
import pytesseract
from PIL import Image
import numpy as np
import cv2
import docx  # python-docx

import integrity

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
# If a PDF's embedded text layer has fewer than this many non-whitespace
# characters, we treat it as "effectively a scanned image" and OCR it
# instead of trusting the (near-empty) text layer.
PDF_TEXT_LAYER_MIN_CHARS = 30
# If OCR itself returns fewer than this many characters, something
# probably went wrong (blank page, unreadable scan) — flag it rather
# than pretending we got a clean read.
OCR_MIN_CHARS_FOR_CONFIDENCE = 15


# ---------------------------------------------------------------------------
# Format detection
# ---------------------------------------------------------------------------

def _detect_format(file_path: str) -> str:
    """Returns one of: 'pdf', 'image', 'docx', 'json', 'csv', 'txt', 'unknown'."""
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".pdf":
        return "pdf"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext == ".docx":
        return "docx"
    if ext == ".json":
        return "json"
    if ext == ".csv":
        return "csv"
    if ext == ".txt":
        return "txt"
    return "unknown"


# ---------------------------------------------------------------------------
# Per-format extractors — each returns (raw_text, extraction_method, issues)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# OCR preprocessing — real phone photos of documents (uneven lighting, low
# contrast, small text) OCR far worse than a clean scan. This step is what
# actually fixes "the system can't read the documents" complaints: it isn't
# a cosmetic filter, it's the difference between Tesseract seeing "0000"
# and seeing "70,000". Every step is deterministic image processing, never
# an LLM, so it doesn't change what the golden rule covers.
# ---------------------------------------------------------------------------

def _preprocess_for_ocr(pil_img: Image.Image) -> Image.Image:
    try:
        img = np.array(pil_img.convert("RGB"))
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)

        # Upscale small images — Tesseract's accuracy drops sharply below
        # ~300 DPI equivalent, and phone photos of a full page are often
        # smaller than that once cropped.
        h, w = gray.shape
        if max(h, w) < 1800:
            scale = 1800 / max(h, w)
            gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

        # Denoise, then even out uneven lighting/shadows from a phone photo
        # before thresholding, so text near a shadowed edge doesn't
        # disappear into pure black.
        gray = cv2.bilateralFilter(gray, 9, 75, 75)
        thresh = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15
        )
        return Image.fromarray(thresh)
    except Exception:
        # Preprocessing is a best-effort accuracy boost — if it errors for
        # any reason, fall back to OCRing the original image rather than
        # losing the document entirely.
        return pil_img


def _ocr_with_fallback(pil_img: Image.Image) -> str:
    """
    Runs OCR on the preprocessed image; if that comes back too thin,
    retries on the raw original — some documents (very light print,
    color-coded stamps) OCR better without preprocessing, and we'd
    rather try twice than report "unreadable" on a real document.
    """
    processed = _preprocess_for_ocr(pil_img)
    text = pytesseract.image_to_string(processed, config="--psm 3")
    if len(text.strip()) < OCR_MIN_CHARS_FOR_CONFIDENCE:
        raw_text = pytesseract.image_to_string(pil_img, config="--psm 3")
        if len(raw_text.strip()) > len(text.strip()):
            return raw_text
    return text


def _extract_pdf(file_path: str) -> tuple[str, str, list[str]]:
    """
    Tries the embedded text layer first (fast, exact, no OCR errors).
    Falls back to OCR page-by-page if the text layer is too thin — that's
    the signal a PDF is actually a scanned image wrapped in a PDF
    container, which text-layer extraction alone would silently miss.
    """
    issues = []
    try:
        doc = fitz.open(file_path)
        text_layer = "\n".join(page.get_text() for page in doc)
    except Exception as e:
        issues.append(f"pdf_open_failed: {e}")
        return "", "failed", issues

    if len(text_layer.strip()) >= PDF_TEXT_LAYER_MIN_CHARS:
        doc.close()
        return text_layer, "text_layer", issues

    # Thin/empty text layer -> render each page to an image and OCR it.
    issues.append("pdf_text_layer_too_thin_fell_back_to_ocr")
    ocr_chunks = []
    for page in doc:
        pix = page.get_pixmap(dpi=300)  # higher DPI = better OCR accuracy
        img_bytes = pix.tobytes("png")
        img = Image.open(io.BytesIO(img_bytes))
        ocr_chunks.append(_ocr_with_fallback(img))
    doc.close()

    ocr_text = "\n".join(ocr_chunks)
    if len(ocr_text.strip()) < OCR_MIN_CHARS_FOR_CONFIDENCE:
        issues.append("low_ocr_confidence_near_empty_result")
    return ocr_text, "ocr", issues


def _extract_image(file_path: str) -> tuple[str, str, list[str]]:
    """Straight OCR — a photo/scan has no text layer to try first."""
    issues = []
    try:
        img = Image.open(file_path)
        text = _ocr_with_fallback(img)
    except Exception as e:
        issues.append(f"ocr_failed: {e}")
        return "", "failed", issues

    if len(text.strip()) < OCR_MIN_CHARS_FOR_CONFIDENCE:
        issues.append("low_ocr_confidence_near_empty_result")
    return text, "ocr", issues


def _extract_docx(file_path: str) -> tuple[str, str, list[str]]:
    issues = []
    try:
        d = docx.Document(file_path)
        parts = [p.text for p in d.paragraphs if p.text.strip()]
        for table in d.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text for cell in row.cells))
        text = "\n".join(parts)
    except Exception as e:
        issues.append(f"docx_read_failed: {e}")
        return "", "failed", issues

    if not text.strip():
        issues.append("empty_docx_content")
    return text, "docx", issues


def _extract_json(file_path: str) -> tuple[str, str, list[str]]:
    issues = []
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Flatten to readable text so downstream field extraction (which
        # expects plain text) can work on it the same way as any other doc.
        text = json.dumps(data, indent=2)
    except Exception as e:
        issues.append(f"json_parse_failed: {e}")
        return "", "failed", issues
    return text, "direct", issues


def _extract_csv(file_path: str) -> tuple[str, str, list[str]]:
    issues = []
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception as e:
        issues.append(f"csv_read_failed: {e}")
        return "", "failed", issues
    if not text.strip():
        issues.append("empty_csv_content")
    return text, "direct", issues


def _extract_txt(file_path: str) -> tuple[str, str, list[str]]:
    issues = []
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception as e:
        issues.append(f"txt_read_failed: {e}")
        return "", "failed", issues
    if not text.strip():
        issues.append("empty_txt_content")
    return text, "direct", issues


# ---------------------------------------------------------------------------
# Integrity hook — only meaningful for images / scanned PDFs
# ---------------------------------------------------------------------------

def run_integrity_checks(file_path: str) -> dict[str, Any]:
    """
    Thin wrapper around integrity.check_integrity(). Kept as its own
    function (rather than calling integrity.py directly everywhere) so
    the interface here matches what the build spec expects and so
    non-image formats can skip it cheaply without importing anything
    image-specific at the call site.
    """
    return integrity.check_integrity(file_path)


# ---------------------------------------------------------------------------
# Top-level entry point
# ---------------------------------------------------------------------------

def extract_text(file_path: str, document_id: str | None = None) -> dict[str, Any]:
    """
    The single function the rest of the pipeline calls. Detects format,
    routes to the right extractor, and — for images or PDFs that turned
    out to be scans — also runs the integrity checks and folds the
    result in, so app_core.py gets everything from one call.

    Returns:
    {
        "document_id": str,
        "raw_text": str,
        "extraction_method": "text_layer"|"ocr"|"docx"|"direct"|"failed",
        "file_format": "pdf"|"image"|"docx"|"json"|"csv"|"txt"|"unknown",
        "extraction_issues": [str, ...],
        "integrity_result": dict | None,  # only populated for images/scanned PDFs
    }
    """
    document_id = document_id or f"doc_{uuid.uuid4().hex[:8]}"

    if not os.path.exists(file_path):
        return {
            "document_id": document_id, "raw_text": "", "extraction_method": "failed",
            "file_format": "unknown", "extraction_issues": ["file_not_found"],
            "integrity_result": None,
        }

    file_format = _detect_format(file_path)
    integrity_result = None

    if file_format == "pdf":
        raw_text, method, issues = _extract_pdf(file_path)
        # A PDF only gets an integrity check once we know it was actually
        # OCR'd — i.e. it turned out to be a scanned image, so the same
        # tamper concerns as a plain photo apply to it.
        if method == "ocr":
            try:
                integrity_result = run_integrity_checks(file_path)
            except Exception as e:
                integrity_result = {"integrity_score": 0.0, "tamper_score": 1.0,
                                    "is_tampered": True, "tamper_level": "unknown_untrusted",
                                    "issues": [f"integrity_check_failed: {e}"]}
                issues.append(f"integrity_check_failed: {e}")
    elif file_format == "image":
        raw_text, method, issues = _extract_image(file_path)
        try:
            integrity_result = run_integrity_checks(file_path)
        except Exception as e:
            integrity_result = {"integrity_score": 0.0, "tamper_score": 1.0,
                                "is_tampered": True, "tamper_level": "unknown_untrusted",
                                "issues": [f"integrity_check_failed: {e}"]}
            issues.append(f"integrity_check_failed: {e}")
    elif file_format == "docx":
        raw_text, method, issues = _extract_docx(file_path)
    elif file_format == "json":
        raw_text, method, issues = _extract_json(file_path)
    elif file_format == "csv":
        raw_text, method, issues = _extract_csv(file_path)
    elif file_format == "txt":
        raw_text, method, issues = _extract_txt(file_path)
    else:
        raw_text, method, issues = "", "failed", [f"unsupported_file_extension: {file_path}"]

    return {
        "document_id": document_id,
        "text": raw_text,           # app_core.py reads this key
        "raw_text": raw_text,       # kept for callers using the spec's key name
        "method": method,           # app_core.py reads this key
        "extraction_method": method,
        "file_format": file_format,
        "extraction_issues": issues,
        "integrity_result": integrity_result,
    }


# ---------------------------------------------------------------------------
# __main__ test block
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import json as _json
    import tempfile

    if len(sys.argv) > 1:
        test_path = sys.argv[1]
    else:
        # Zero-setup smoke test: write a throwaway .txt so `python ingest.py`
        # works with no sample files on disk.
        test_path = os.path.join(tempfile.gettempdir(), "kubera_ingest_test.txt")
        with open(test_path, "w") as f:
            f.write("Payslip - ABC Tech Solutions - Monthly Income: 70000 INR - Employee: Priya Sharma")
        print(f"No file path given — testing against a synthetic .txt at {test_path}\n")

    result = extract_text(test_path)
    printable = {k: v for k, v in result.items() if k != "integrity_result"}
    print(json.dumps(printable, indent=2))
    if result["integrity_result"]:
        print("\nintegrity_result:")
        print(json.dumps({k: v for k, v in result["integrity_result"].items() if k != "flagged_regions"}, indent=2))

    assert result["document_id"]
    assert result["extraction_method"] in {"text_layer", "ocr", "docx", "direct", "failed"}
    print("\nAll assertions passed.")
