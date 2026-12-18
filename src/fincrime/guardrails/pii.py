"""PII redaction for logs, traces, error messages and stored tool-call parameters.

Two layers:
1. Patterns: e-mail addresses, phone numbers, card numbers (Luhn-checked), IBANs, dates of birth
   written next to "born"/"DOB".
2. Known names: every customer's full name from the database (the synthetic stand-in for a
   Presidio-style NER model), matched case-insensitively on word boundaries.

The audit log itself stores only a hash of the parameters, so it never holds PII; this module
covers everything else that leaves the access-controlled case record.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE = re.compile(r"(?<![\w-])\+?\d[\d ()-]{8,}\d(?![\w-])")
CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
DOB = re.compile(r"\b(born|dob|date of birth)\b[:\s]*\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", re.I)
# Internal ids (TXN-, CUS-, ...) are pseudonymous keys, not PII: they must survive redaction.
INTERNAL_ID = re.compile(r"\b[A-Z]{2,4}-\d{5,7}\b")
PII_KEYS = {"name", "full_name", "date_of_birth", "email", "phone", "address", "screened_name"}


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


@lru_cache(maxsize=4)
def _name_pattern(db_url: str) -> re.Pattern[str] | None:
    from fincrime.db.models import Customer
    from fincrime.db.session import session_scope

    names: set[str] = set()
    for db in session_scope(db_url):
        names = {n for n in db.scalars(select(Customer.full_name)) if n and len(n) > 4}
    if not names:
        return None
    alts = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"\b(?:{alts})\b", re.I)


def name_pattern(db: Session | None = None, db_url: str | None = None) -> re.Pattern[str] | None:
    if db_url is None:
        if db is not None:
            db_url = str(db.get_bind().url)
        else:
            from fincrime.config import get_settings

            db_url = get_settings().db_url()
    try:
        return _name_pattern(db_url)
    except Exception:  # no database yet (e.g. before `generate`): patterns only
        return None


def redact(text: str, names: re.Pattern[str] | None = None) -> str:
    """Replace PII in free text. Internal ids are kept."""
    if not text:
        return text
    keep: dict[str, str] = {}

    def hold(m: re.Match[str]) -> str:
        keep[f"\x00{len(keep)}\x00"] = m.group(0)
        return f"\x00{len(keep) - 1}\x00"

    out = INTERNAL_ID.sub(hold, text)
    out = EMAIL.sub("[EMAIL]", out)
    out = DOB.sub(lambda m: f"{m.group(1)} [DOB]", out)
    out = IBAN.sub("[IBAN]", out)
    out = CARD.sub(lambda m: "[CARD]" if _luhn(re.sub(r"\D", "", m.group(0))) else m.group(0), out)
    out = PHONE.sub("[PHONE]", out)
    if names is not None:
        out = names.sub("[NAME]", out)
    for k, v in keep.items():
        out = out.replace(k, v)
    return out


def redact_obj(obj: Any, names: re.Pattern[str] | None = None) -> Any:
    """Redact strings inside dicts/lists; values under PII keys are replaced entirely."""
    if isinstance(obj, dict):
        return {
            k: ("[REDACTED]" if k in PII_KEYS and isinstance(v, str) and v else redact_obj(v, names))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_obj(v, names) for v in obj]
    if isinstance(obj, str):
        return redact(obj, names)
    return obj


def digest(value: Any) -> str:
    """Stable fingerprint of a redacted value (lower-cased, trimmed) so evaluations can still check
    that the right value was used without storing it."""
    import hashlib

    return hashlib.sha256(str(value).strip().lower().encode()).hexdigest()[:16]


def redacted_digests(params: dict[str, Any]) -> dict[str, str]:
    return {k: digest(v) for k, v in params.items() if k in PII_KEYS and isinstance(v, str) and v}


class RedactingFilter(logging.Filter):
    """Logging filter: redacts the formatted message of every record (pattern layer only)."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        clean = redact(msg, name_pattern())
        if clean != msg:
            record.msg, record.args = clean, None
        return True


def install_log_redaction(logger_name: str = "fincrime") -> None:
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, RedactingFilter) for f in logger.filters):
        logger.addFilter(RedactingFilter())


__all__ = ["digest", "install_log_redaction", "name_pattern", "redact", "redact_obj", "redacted_digests"]
