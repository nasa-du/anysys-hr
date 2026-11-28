"""Engine version and formula-hash helpers.

The engine version is a semantic compatibility marker recorded on every
calculation and formula revision. A semantic change requires a bump here and
synchronized golden cases; it is not a mechanism for replaying old code.
"""

import hashlib
import json
from collections.abc import Mapping

ENGINE_VERSION = "1.0.0"


def formula_hash(effective_formulas: Mapping[str, str]) -> str:
    """Return the stable sha256 hash of a formula set plus the engine version."""
    payload = {
        "engine_version": ENGINE_VERSION,
        "formulas": sorted(effective_formulas.items()),
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
