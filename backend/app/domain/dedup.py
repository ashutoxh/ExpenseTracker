from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

# FROZEN normalization version. NEVER alter normalize_raw_description_v1 without
# bumping FINGERPRINT_VERSION and adding a migration that recomputes stored fingerprints.
FINGERPRINT_VERSION = 1

_WS_RE = re.compile(r"\s+")


def normalize_raw_description_v1(raw_description: str) -> str:
    """Frozen v1 normalization of immutable raw description for Layer-2 fingerprinting."""
    return _WS_RE.sub(" ", raw_description.upper()).strip()


def compute_fingerprint_v1(
    *,
    account_id: int,
    post_date: str,
    amount_cents: int,
    raw_description: str,
    occurrence_index: int,
) -> str:
    """Compute deterministic SHA-256 Layer-2 fingerprint for a transaction row."""
    norm_desc = normalize_raw_description_v1(raw_description)
    payload = f"v{FINGERPRINT_VERSION}|{account_id}|{post_date}|{amount_cents}|{norm_desc}|{occurrence_index}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def assign_file_fingerprints(
    rows: list[tuple[str, int, str]],
    *,
    account_id: int,
) -> list[str]:
    """Compute Layer-2 fingerprints with 1-based intra-file occurrence counters.

    Each input tuple is (post_date, amount_cents, raw_description).
    Two identical real charges on the same day in the same file receive occurrence_index 1 and 2,
    so both survive, while re-importing an overlapping export reproduces 1 and 2 and deduplicates cleanly.
    """
    counts: Counter[tuple[str, int, str]] = Counter()
    result: list[str] = []
    for post_date, amount_cents, raw_desc in rows:
        norm_desc = normalize_raw_description_v1(raw_desc)
        key = (post_date, amount_cents, norm_desc)
        counts[key] += 1
        result.append(
            compute_fingerprint_v1(
                account_id=account_id,
                post_date=post_date,
                amount_cents=amount_cents,
                raw_description=raw_desc,
                occurrence_index=counts[key],
            )
        )
    return result


def validate_qfx_fitids(fitids: list[str | None]) -> bool:
    """Return True iff every row in the QFX file has a non-empty, non-'0', unique FITID."""
    if not fitids:
        return True
    seen: set[str] = set()
    for raw in fitids:
        if raw is None:
            return False
        cleaned = raw.strip()
        if not cleaned or cleaned == "0":
            return False
        if cleaned in seen:
            return False
        seen.add(cleaned)
    return True


def _tokenize_description(text: str) -> set[str]:
    tokens = re.findall(r"[A-Z0-9]{2,}", text.upper())
    stop = {"THE", "AND", "FOR", "CARD", "PURCHASE", "PAYMENT", "ENDING", "GOOGLE", "PAY"}
    return {t for t in tokens if t not in stop}


def description_similarity(desc_a: str, desc_b: str) -> float:
    """Jaccard token similarity in [0.0, 1.0] for Layer-3 cross-format ranking."""
    ta = _tokenize_description(desc_a)
    tb = _tokenize_description(desc_b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


@dataclass(frozen=True)
class Layer3Candidate:
    index: int
    account_id: int
    post_date: str
    amount_cents: int
    description: str
    source_format: str


def match_cross_format_possible_duplicates(
    incoming: list[Layer3Candidate],
    existing: list[Layer3Candidate],
    *,
    max_days: int = 3,
) -> dict[int, int]:
    """Greedy 1-to-1 cross-format possible duplicate matcher.

    Matches only across DIFFERENT source formats (e.g. pdf <-> csv or qfx <-> pdf)
    with same account_id, same amount_cents, and |date_diff| <= max_days.
    Ranks candidate pairs by (abs_days ASC, description_similarity DESC), never comparing Layer-2 counters.
    Returns mapping {incoming_index: existing_id}.
    """
    scored_pairs: list[tuple[int, float, int, int]] = []
    for inc in incoming:
        inc_date = date.fromisoformat(inc.post_date)
        for ex in existing:
            if inc.account_id != ex.account_id:
                continue
            if inc.amount_cents != ex.amount_cents:
                continue
            if inc.source_format == ex.source_format:
                continue
            ex_date = date.fromisoformat(ex.post_date)
            days_diff = abs((inc_date - ex_date).days)
            if days_diff > max_days:
                continue
            sim = description_similarity(inc.description, ex.description)
            scored_pairs.append((days_diff, -sim, inc.index, ex.index))

    scored_pairs.sort()
    matched: dict[int, int] = {}
    used_existing: set[int] = set()
    for _, _, inc_idx, ex_idx in scored_pairs:
        if inc_idx in matched or ex_idx in used_existing:
            continue
        matched[inc_idx] = ex_idx
        used_existing.add(ex_idx)
    return matched
