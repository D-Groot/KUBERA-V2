"""
integrity.py — KUBERA v2

Deterministic image-integrity checking. NO LLM calls — this is pure
OpenCV / Pillow arithmetic, because "was this photo edited" must be a
number you can defend to a judge, not a model's opinion.

Three signals are combined into one integrity_score (1.0 = clean):

  1. Error Level Analysis (ELA)  — resave the image at a fixed JPEG
     quality and diff it against the original. Real (never-edited)
     photos degrade almost uniformly across the whole frame when
     re-compressed. A region that was pasted in, cloned, or edited in
     an image editor was compressed at a *different* history, so it
     "lights up" brighter than its surroundings in the diff. We don't
     need to know *what* was edited, only that some region's error
     level doesn't match the rest of the image.
  2. EXIF metadata check — flags obvious "edited with Photoshop/GIMP/
     Snapseed" software tags, and flags a missing-EXIF image (common
     for screenshots, which are a common fraud vector for "photos" of
     documents).
  3. Blur / resolution check — a Laplacian-variance blur score plus a
     minimum-resolution check. Very blurry or very low-res images
     aren't necessarily fraud, but they ARE evidence the officer can't
     rely on them, so we still want it to depress the score.

None of these three checks alone proves tampering — that's why we
combine them into one score instead of hard-failing on any single
signal, and why trust.py treats "questionable_quality" as its own
state (escalate to a human) rather than an auto-reject.
"""

from __future__ import annotations
from typing import Any
import os

import numpy as np
from PIL import Image, ImageChops, ExifTags
import cv2

# ---------------------------------------------------------------------------
# Tunable constants
# ---------------------------------------------------------------------------

ELA_JPEG_QUALITY = 90          # quality we resave at, per the spec prompt
ELA_DIFF_THRESHOLD = 45.0      # pixel diff (0-255 scale) above which a region counts as "flagged"
ELA_REGION_MIN_AREA = 250      # ignore tiny noise specks smaller than this many pixels

BLUR_LAPLACIAN_FLOOR = 80.0    # below this variance, the image is "too blurry to trust"
MIN_RESOLUTION_PX = 400        # width or height below this is "too small to trust"

# Software tags that indicate deliberate photo editing (not just phone
# camera firmware, which also writes an EXIF Software tag).
SUSPICIOUS_SOFTWARE_TAGS = [
    "photoshop", "gimp", "snapseed", "facetune", "picsart",
    "lightroom", "pixlr", "canva",
]

# How the three sub-scores combine into integrity_score. Must sum to 1.0.
WEIGHT_ELA = 0.5
WEIGHT_EXIF = 0.2
WEIGHT_BLUR = 0.3
assert abs(WEIGHT_ELA + WEIGHT_EXIF + WEIGHT_BLUR - 1.0) < 1e-9


# ---------------------------------------------------------------------------
# 1. Error Level Analysis
# ---------------------------------------------------------------------------

def run_ela_check(image_path: str, threshold: float = ELA_DIFF_THRESHOLD) -> dict[str, Any]:
    """
    Re-saves the image at ELA_JPEG_QUALITY and diffs it pixel-by-pixel
    against the original. Returns a 0-1 tamper_score (higher = more
    suspicious), a list of flagged bounding-box regions, and the path to
    a saved diff visualization (bright regions = high error = most
    interesting to look at for the demo UI).
    """
    try:
        original = Image.open(image_path).convert("RGB")
    except Exception as e:
        return {
            "tamper_score": 0.0, "is_tampered": False, "flagged_regions": [],
            "ela_image_path": None, "issue": f"could_not_open_image: {e}",
        }

    resaved_path = _tmp_path(image_path, suffix="_ela_resaved.jpg")
    original.save(resaved_path, "JPEG", quality=ELA_JPEG_QUALITY)
    resaved = Image.open(resaved_path)

    # Amplify the diff so it's actually visible/usable — ELA diffs are
    # normally very faint (a handful of grey levels), so we scale up.
    diff = ImageChops.difference(original, resaved)
    diff_array = np.array(diff).astype(np.float32)
    diff_gray = diff_array.mean(axis=2)  # collapse RGB -> single error-level channel

    max_diff = diff_gray.max() if diff_gray.size else 0.0
    scale = 255.0 / max_diff if max_diff > 0 else 1.0
    diff_scaled = np.clip(diff_gray * scale, 0, 255).astype(np.uint8)

    # Find connected regions where the (unscaled) error level clearly
    # exceeds the threshold — these are the "doesn't match the rest of
    # the photo's compression history" spots.
    mask = (diff_gray > threshold).astype(np.uint8) * 255
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    flagged_regions = []
    for c in contours:
        area = cv2.contourArea(c)
        if area >= ELA_REGION_MIN_AREA:
            x, y, w, h = cv2.boundingRect(c)
            flagged_regions.append((int(x), int(y), int(w), int(h)))

    # tamper_score: fraction of pixels that are "hot" in the diff, plus a
    # bump for how many distinct regions were found (a single hot blob is
    # more likely a JPEG artifact; several separate hot regions is a
    # stronger signal of localized editing).
    hot_pixel_fraction = float((diff_gray > threshold).sum()) / diff_gray.size
    region_bump = min(0.3, 0.06 * len(flagged_regions))
    tamper_score = min(1.0, hot_pixel_fraction * 4.0 + region_bump)

    # Save the amplified diff image — this is what the demo UI shows
    # next to the original ("here's exactly what looked off").
    ela_image_path = _tmp_path(image_path, suffix="_ela_diff.png")
    Image.fromarray(diff_scaled).save(ela_image_path)

    try:
        os.remove(resaved_path)
    except OSError:
        pass

    return {
        "tamper_score": round(tamper_score, 3),
        "is_tampered": tamper_score >= 0.35,   # calibrated conservative: flag for review, don't auto-condemn
        "flagged_regions": flagged_regions,
        "ela_image_path": ela_image_path,
    }


def _tmp_path(original_path: str, suffix: str) -> str:
    base, _ext = os.path.splitext(original_path)
    return f"{base}{suffix}"


# ---------------------------------------------------------------------------
# 2. EXIF metadata check
# ---------------------------------------------------------------------------

def check_exif_metadata(image_path: str) -> dict[str, Any]:
    """
    Looks for an EXIF 'Software' tag naming a known photo editor, and
    notes whether EXIF is present at all. Returns a 0-1 exif_score
    (1.0 = no red flags) plus the raw issues found.
    """
    issues = []
    try:
        img = Image.open(image_path)
        exif_raw = img.getexif()
    except Exception as e:
        return {"exif_score": 0.5, "issues": [f"could_not_read_exif: {e}"]}

    if not exif_raw:
        # Missing EXIF isn't proof of tampering (many legitimate sources
        # strip it), but it does mean we can't rule editing software out,
        # so it's a mild ding, not a hard flag.
        issues.append("no_exif_metadata_present")
        return {"exif_score": 0.8, "issues": issues}

    exif = {ExifTags.TAGS.get(tag_id, tag_id): value for tag_id, value in exif_raw.items()}
    software = str(exif.get("Software", "")).lower()

    if software:
        for tag in SUSPICIOUS_SOFTWARE_TAGS:
            if tag in software:
                issues.append(f"edited_with_software_tag: {software}")
                return {"exif_score": 0.1, "issues": issues}

    return {"exif_score": 1.0, "issues": issues}


# ---------------------------------------------------------------------------
# 3. Blur / resolution check
# ---------------------------------------------------------------------------

def check_blur_and_resolution(image_path: str) -> dict[str, Any]:
    """
    Laplacian-variance blur detection (a sharp image has high-frequency
    edges -> high variance; a blurry one is smoothed out -> low variance)
    plus a minimum-resolution floor. Returns a 0-1 clarity_score.
    """
    img = cv2.imread(image_path)
    if img is None:
        return {"clarity_score": 0.5, "issues": ["could_not_read_image_for_blur_check"]}

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()
    h, w = gray.shape[:2]

    issues = []
    blur_ok = laplacian_var >= BLUR_LAPLACIAN_FLOOR
    res_ok = min(h, w) >= MIN_RESOLUTION_PX

    if not blur_ok:
        issues.append(f"image_too_blurry (laplacian_var={laplacian_var:.1f})")
    if not res_ok:
        issues.append(f"resolution_too_low ({w}x{h})")

    # Score smoothly rather than a hard 0/1 cliff: partial credit for
    # being "somewhat" below the floor rather than punishing everything
    # below the threshold equally.
    blur_component = min(1.0, laplacian_var / BLUR_LAPLACIAN_FLOOR)
    res_component = min(1.0, min(h, w) / MIN_RESOLUTION_PX)
    clarity_score = round(0.6 * blur_component + 0.4 * res_component, 3)
    clarity_score = min(1.0, clarity_score)

    return {"clarity_score": clarity_score, "issues": issues}


# ---------------------------------------------------------------------------
# 4. Combined entry point — this is what ingest.py / app_core.py calls.
# ---------------------------------------------------------------------------

def check_integrity(image_path: str) -> dict[str, Any]:
    """
    Runs all three checks and combines them into one integrity_score.
    This is the single function the rest of the pipeline should call.

    Returns:
    {
        "integrity_score": float 0-1  (1.0 = clean),
        "is_tampered": bool,          (True if ELA alone crossed its own threshold)
        "tamper_score": float,        (ELA's raw score, kept for trust.py's contradiction/flag logic)
        "flagged_regions": [(x,y,w,h), ...],
        "ela_image_path": str | None,
        "issues": [str, ...],         (union of every sub-check's issues)
    }
    """
    ela_result = run_ela_check(image_path)
    exif_result = check_exif_metadata(image_path)
    blur_result = check_blur_and_resolution(image_path)

    # ELA's tamper_score is 0=clean..1=bad, so its contribution to the
    # combined score is inverted.
    ela_component = 1.0 - ela_result["tamper_score"]

    integrity_score = round(
        WEIGHT_ELA * ela_component
        + WEIGHT_EXIF * exif_result["exif_score"]
        + WEIGHT_BLUR * blur_result["clarity_score"],
        3,
    )

    all_issues = list(exif_result["issues"]) + list(blur_result["issues"])
    if ela_result.get("issue"):
        all_issues.append(ela_result["issue"])
    if ela_result["is_tampered"]:
        all_issues.append(f"ela_flagged_regions: {len(ela_result['flagged_regions'])}")

    return {
        "integrity_score": integrity_score,
        "is_tampered": ela_result["is_tampered"],
        "tamper_score": ela_result["tamper_score"],
        "tamper_level": ("high" if ela_result["is_tampered"] or exif_result["exif_score"] <= 0.2
                         else "medium" if ela_result["tamper_score"] >= 0.15 or all_issues
                         else "low"),
        "flagged_regions": ela_result["flagged_regions"],
        "ela_image_path": ela_result["ela_image_path"],
        "issues": all_issues,
    }


# ---------------------------------------------------------------------------
# __main__ test block
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import json

    if len(sys.argv) > 1:
        test_image = sys.argv[1]
    else:
        # Generate a throwaway synthetic test image so `python integrity.py`
        # works with zero setup — a clean solid-color JPEG (won't trigger
        # ELA, since it has nothing that was pasted in).
        test_image = "/tmp/kubera_integrity_test.jpg"
        synthetic = Image.new("RGB", (800, 600), color=(120, 140, 160))
        synthetic.save(test_image, "JPEG", quality=92)
        print(f"No image path given — generated a synthetic test image at {test_image}\n")

    print("=== Full integrity check ===")
    result = check_integrity(test_image)
    print(json.dumps({k: v for k, v in result.items() if k != "flagged_regions"}, indent=2))
    print(f"flagged_regions: {result['flagged_regions']}")

    assert 0.0 <= result["integrity_score"] <= 1.0
    print("\nAll assertions passed.")
