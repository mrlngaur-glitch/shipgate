"""How a stored `gate_evaluation` condition entry is matched back to its check (D45).

Event payloads are redacted unconditionally, condition ids included, so two different
checks can both be stored as `"[REDACTED]"`. Every entry therefore also carries a short
digest of the real id, and every reader that matches an entry to a check goes through here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

from .redaction import mask_strict_secrets, redact_text

#: Under the redaction fallback's 24-character threshold, so the stored value is never
#: masked itself (same reason as the orchestrator's `_FINGERPRINT_HEX_LENGTH`).
_DIGEST_HEX_LENGTH = 16


def is_refused_check_id(condition_id: str) -> bool:
    """D55: a check name that holds a secret. Such a check is not run and its name is
    never recorded; its position in `done_conditions` stands in for it."""
    return mask_strict_secrets(condition_id) != condition_id


def refused_check_label(position: int) -> str:
    """What stands in for a refused name. `position` counts from 1."""
    return f"refused check at done_conditions position {position}"


def refused_check_reason(position: int) -> str:
    return (
        f"rename the check at done_conditions position {position}: its name looks like it "
        "holds a secret, so ShipGate does not run it and does not record the name"
    )


def condition_digest(condition_id: str) -> str:
    return hashlib.sha256(condition_id.encode("utf-8", "surrogatepass")).hexdigest()[:_DIGEST_HEX_LENGTH]


def entries_for_condition(entries: Iterable[dict], condition_id: str) -> list[dict]:
    """The entries of one evaluation that belong to `condition_id`.

    Entries written before D45 have no digest and can only be matched by the masked id,
    which may return several checks' entries: a caller deciding on them must take the
    cautious answer."""
    entries = list(entries)
    digest = condition_digest(condition_id)
    exact = [e for e in entries if e.get("id_digest") == digest]
    if exact:
        return exact
    masked = redact_text(condition_id)
    return [e for e in entries if "id_digest" not in e and e.get("id") == masked]
