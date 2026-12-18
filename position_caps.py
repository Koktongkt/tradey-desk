"""Per-position dollar caps.

`max_position_usd` caps every position. `max_single_share_usd` is a narrow,
whole-share exception: a stock whose single share costs more than the normal
cap, but no more than this limit, may be bought as exactly one share. Every
other trade keeps the normal cap, so ordinary position sizes do not grow.
"""
from __future__ import annotations

import math
from decimal import Decimal
from typing import Any


def _base(cfg: dict[str, Any]) -> Decimal:
    return Decimal(str(cfg["max_position_usd"]))


def max_share_price(cfg: dict[str, Any]) -> Decimal:
    """Highest whole-share price the desk may buy (never below the normal cap)."""
    base = _base(cfg)
    single = cfg.get("max_single_share_usd")
    if isinstance(single, bool) or not isinstance(single, (int, float)) or not math.isfinite(single):
        return base
    return max(base, Decimal(str(single)))


def position_cap(cfg: dict[str, Any], price: Any) -> Decimal:
    """Dollar cap for one position bought at `price`.

    Normal prices get `max_position_usd`. A price above it and within
    `max_single_share_usd` gets exactly that price, which fits one share only.
    """
    base = _base(cfg)
    if isinstance(price, bool) or not isinstance(price, (int, float, Decimal)):
        return base
    value = Decimal(str(price))
    if not value.is_finite() or value <= base:
        return base
    return value if value <= max_share_price(cfg) else base
