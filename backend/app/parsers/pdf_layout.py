from __future__ import annotations

import io
from collections import defaultdict
from typing import Any

import pdfplumber
from pydantic import BaseModel


class PdfWord(BaseModel):
    text: str
    x0: float
    top: float
    x1: float
    bottom: float


class PdfLine(BaseModel):
    top: float
    bottom: float
    text: str
    words: list[PdfWord]


class PdfPageLayout(BaseModel):
    page_number: int
    width: float
    height: float
    text: str
    words: list[PdfWord]
    lines: list[PdfLine]


class PdfDocumentLayout(BaseModel):
    pages: list[PdfPageLayout]


def group_words_into_lines(words: list[PdfWord], y_tolerance: float = 2.5) -> list[PdfLine]:
    """Group words into visual lines sorted top-to-bottom, left-to-right."""
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: (w.top, w.x0))
    buckets: list[list[PdfWord]] = []
    current_bucket: list[PdfWord] = [sorted_words[0]]
    anchor_top = sorted_words[0].top

    for word in sorted_words[1:]:
        if abs(word.top - anchor_top) <= y_tolerance:
            current_bucket.append(word)
        else:
            buckets.append(current_bucket)
            current_bucket = [word]
            anchor_top = word.top
    buckets.append(current_bucket)

    lines: list[PdfLine] = []
    for bucket in buckets:
        bucket_sorted = sorted(bucket, key=lambda w: w.x0)
        lines.append(
            PdfLine(
                top=min(w.top for w in bucket_sorted),
                bottom=max(w.bottom for w in bucket_sorted),
                text=" ".join(w.text for w in bucket_sorted),
                words=bucket_sorted,
            )
        )
    return lines


def extract_pdf_layout(pdf_bytes: bytes) -> PdfDocumentLayout:
    """Extract normalized page/word/line geometry from raw PDF bytes using pdfplumber."""
    pages: list[PdfPageLayout] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            raw_words: list[dict[str, Any]] = page.extract_words(
                x_tolerance=2,
                y_tolerance=2,
                keep_blank_chars=False,
                use_text_flow=False,
            )
            words = [
                PdfWord(
                    text=str(w["text"]),
                    x0=round(float(w["x0"]), 2),
                    top=round(float(w["top"]), 2),
                    x1=round(float(w["x1"]), 2),
                    bottom=round(float(w["bottom"]), 2),
                )
                for w in raw_words
                if str(w.get("text", "")).strip()
            ]
            # Sort deterministically by visual top, then x0
            words.sort(key=lambda w: (w.top, w.x0))
            lines = group_words_into_lines(words)
            raw_text = page.extract_text(layout=False) or ""
            # Also rebuild visual text from lines so line order matches visual rendering
            visual_lines = "\n".join(line.text for line in lines)
            combined_text = visual_lines if visual_lines else raw_text
            pages.append(
                PdfPageLayout(
                    page_number=idx,
                    width=round(float(page.width), 2),
                    height=round(float(page.height), 2),
                    text=combined_text,
                    words=words,
                    lines=lines,
                )
            )
    return PdfDocumentLayout(pages=pages)


def group_words_by_x_crop(
    words: list[PdfWord],
    *,
    min_x0: float = 0.0,
    max_x1: float = 10000.0,
    y_tolerance: float = 2.5,
) -> list[PdfLine]:
    """Filter words to a horizontal band and assemble sorted visual lines."""
    cropped = [w for w in words if w.x0 >= min_x0 and w.x1 <= max_x1]
    return group_words_into_lines(cropped, y_tolerance=y_tolerance)


def cluster_by_column(words: list[PdfWord], tolerance: float = 5.0) -> dict[float, list[PdfWord]]:
    """Helper for inspecting column alignments in statement pages."""
    cols: dict[float, list[PdfWord]] = defaultdict(list)
    for w in words:
        matched = next((k for k in cols if abs(k - w.x0) <= tolerance), None)
        if matched is None:
            cols[w.x0].append(w)
        else:
            cols[matched].append(w)
    return dict(sorted(cols.items()))
