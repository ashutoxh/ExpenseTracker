from __future__ import annotations

import re

_MULTI_SPACE_RE = re.compile(r"\s+")
_ORDER_NUMBER_RE = re.compile(r"\bORDER\s+NUMBER\s+[A-Z0-9-]+\b", re.IGNORECASE)
_WALLET_RE = re.compile(r"\b(?:GOOGLE|APPLE)\s+PAY\s+ENDING\s+IN\s+\d{4}\b", re.IGNORECASE)
_CARD_ENDING_RE = re.compile(r"\bCARD\s+\d{4}\b", re.IGNORECASE)
_LEADING_CARD_PURCHASE_RE = re.compile(r"^CARD\s+PURCHASE\s+(?:\d{2}/\d{2}\s+)?", re.IGNORECASE)
_LEADING_MM_DD_RE = re.compile(r"^\d{2}/\d{2}\s+")
_PROCESSOR_PREFIX_RE = re.compile(
    r"^(?:SQ\s*\*|TST\s*\*|PAYPAL\s*\*|SP\s+|POS\s+DEBIT\s+|CHECKCARD\s+)",
    re.IGNORECASE,
)
_TRAILING_STATE_RE = re.compile(r"\s+(?:[A-Z]{2})(?:\s+\d{5}(?:-\d{4})?)?$")
_PHONE_RE = re.compile(r"\b\d{3}[-.\s]?\d{3}[-.\s]?\d{4}\b")
_STORE_NUM_RE = re.compile(r"\s+#\d+\b")
_LONG_DIGITS_RE = re.compile(r"\s+\d{5,}\b")
_HELP_URL_RE = re.compile(r"\bHELP\.UBER\.COM\b", re.IGNORECASE)
_AMZN_DOMAIN_RE = re.compile(r"\bAMZN\.COM/BILL\b", re.IGNORECASE)


def clean_merchant_name(raw_description: str, alias_map: dict[str, str] | None = None) -> str:
    """Normalize bank/card raw description into a canonical merchant name.

    Rules:
    - Collapse multiple whitespace first (keeps UBER *EATS distinct from UBER *TRIP).
    - Strip payment processor prefixes (SQ *, TST*, PAYPAL *, etc.), store numbers, phone/city/state.
    - Disambiguate UBER *EATS -> Uber Eats vs UBER *TRIP -> Uber.
    - Fold DOORDASH* / DD *DOORDASH* variants -> DoorDash.
    - Fold AMAZON / AMZN MKTP / AMAZON PRIME* variants -> Amazon.
    """
    collapsed = _MULTI_SPACE_RE.sub(" ", raw_description).strip()
    upper = collapsed.upper()

    # Check explicit alias map first (longest pattern wins)
    if alias_map:
        for pattern in sorted(alias_map.keys(), key=len, reverse=True):
            if pattern.upper() in upper:
                return alias_map[pattern]

    # Built-in canonical disambiguations
    if "UBER *EATS" in upper or "UBEREATS" in upper:
        return "Uber Eats"
    if "UBER *TRIP" in upper or "UBER TRIP" in upper:
        return "Uber"
    if "DOORDASH" in upper:
        return "DoorDash"
    if "AMAZON WEB SERVICES" in upper or "AWS.AMAZON" in upper:
        return "Amazon Web Services"
    if "AMAZON PRIME" in upper or "AMZN MKTP" in upper or "AMAZON.COM" in upper or "AMAZON MKTPL" in upper:
        return "Amazon"

    # Generic cleanup
    text = _ORDER_NUMBER_RE.sub("", collapsed)
    text = _WALLET_RE.sub("", text)
    text = _CARD_ENDING_RE.sub("", text)
    text = _LEADING_CARD_PURCHASE_RE.sub("", text)
    text = _LEADING_MM_DD_RE.sub("", text)
    text = _PROCESSOR_PREFIX_RE.sub("", text)
    text = _HELP_URL_RE.sub("", text)
    text = _AMZN_DOMAIN_RE.sub("", text)
    text = _PHONE_RE.sub("", text)
    text = _STORE_NUM_RE.sub("", text)
    text = _LONG_DIGITS_RE.sub("", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip(" -*")
    text = _TRAILING_STATE_RE.sub("", text).strip(" -*")

    if not text:
        return collapsed[:60]

    # Remove trailing city when common pattern "<MERCHANT> <CITY>" with >2 words or known uppercase
    # Keep concise title-casing while preserving acronyms like MBTA, CVS
    words = text.split()
    formatted_words: list[str] = []
    for w in words:
        if len(w) <= 4 and w.isupper() and w.isalpha():
            formatted_words.append(w)
        elif "/" in w:
            formatted_words.append("/".join(part.capitalize() for part in w.split("/")))
        elif "-" in w and any(ch.isdigit() for ch in w):
            formatted_words.append(w.split("-")[0].upper())
        else:
            formatted_words.append(w.capitalize())

    result = " ".join(formatted_words).strip()
    # Collapse e.g. "Mbta" -> "MBTA"
    if result.upper().startswith("MBTA"):
        return "MBTA"
    return result
