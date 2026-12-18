"""Extractor interface and shared parsing helpers."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Protocol

from ..gst import CHARSET, gstin_check_char
from ..models import Invoice

_LETTER_TO_DIGIT = str.maketrans(
    {"O": "0", "o": "0", "Q": "0", "D": "0", "I": "1", "l": "1", "L": "1", "S": "5", "s": "5", "B": "8", "Z": "2"}
)
_DIGIT_TO_LETTER = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z"})
_GSTIN_DIGIT_POS = (0, 1, 7, 8, 9, 10)
_GSTIN_LETTER_POS = (2, 3, 4, 5, 6, 11)

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


@dataclass
class ExtractionResult:
    invoice: Invoice | None
    missing: list[str] = field(default_factory=list)
    repaired: list[str] = field(default_factory=list)  # fields where an OCR repair was applied
    input_tokens: int = 0
    output_tokens: int = 0


class Extractor(Protocol):
    name: str

    def extract(self, text: str, doc_id: str) -> ExtractionResult: ...


def repair_gstin(raw: str) -> tuple[str, bool]:
    """Undo scanner digit/letter swaps using what each GSTIN position is allowed to hold.

    Returns the repaired value and whether anything changed. If the repaired
    value still fails the check digit, the raw value is returned unchanged so
    validation reports it rather than the extractor hiding a real error.
    """
    g = raw.strip().upper()
    if len(g) != 15:
        return g, False
    chars = list(g)
    for i in _GSTIN_DIGIT_POS:
        chars[i] = chars[i].translate(_LETTER_TO_DIGIT)
    for i in _GSTIN_LETTER_POS:
        chars[i] = chars[i].translate(_DIGIT_TO_LETTER)
    if chars[13] == "2":
        chars[13] = "Z"
    candidate = "".join(chars)
    # The check character may legitimately be a letter or a digit, so it is never "repaired":
    # swapping it until the check passes would turn a wrong GSTIN into some other valid one.
    if all(c in CHARSET for c in candidate[:14]) and gstin_check_char(candidate[:14]) == candidate[14]:
        return candidate, candidate != g
    # Position 13 (entity number) may hold a digit or a letter. Try the scanner look-alike there and accept it
    # only if the printed check character then verifies.
    alt = candidate[12].translate(_LETTER_TO_DIGIT) if candidate[12].isalpha() else candidate[12].translate(_DIGIT_TO_LETTER)
    if alt != candidate[12] and alt != "0":
        swapped = candidate[:12] + alt + candidate[13:]
        if all(c in CHARSET for c in swapped[:14]) and gstin_check_char(swapped[:14]) == swapped[14]:
            return swapped, True
    return g, False


def parse_amount(raw: str) -> Decimal | None:
    s = re.sub(r"(?i)(rs\.?|inr|₹|only)", "", raw).strip()
    s = s.translate(_LETTER_TO_DIGIT).replace(",", "").replace(" ", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return Decimal(m.group(0)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def parse_decimal(raw: str) -> Decimal | None:
    s = raw.strip().translate(_LETTER_TO_DIGIT).replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", s)
    return Decimal(m.group(0)) if m else None


def parse_date(raw: str) -> dt.date | None:
    s = raw.strip()
    m = re.search(r"(\w{1,2})[-/.](\w{1,3})[-/.](\w{2,4})", s)
    if not m:
        return None
    d_s, m_s, y_s = m.groups()
    try:
        day = int(d_s.translate(_LETTER_TO_DIGIT))
        month_key = m_s.lower()[:3]
        month = MONTHS[month_key] if month_key in MONTHS else int(m_s.translate(_LETTER_TO_DIGIT))
        year = int(y_s.translate(_LETTER_TO_DIGIT))
        if year < 100:
            year += 2000
        return dt.date(year, month, day)
    except (ValueError, KeyError):
        return None


def repair_digits(token: str) -> str:
    return token.translate(_LETTER_TO_DIGIT)
