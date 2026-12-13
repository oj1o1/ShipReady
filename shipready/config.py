"""Where shipready keeps its state, and company-wide policy defaults.

Everything lives under one folder (SHIPREADY_HOME, default ./.shipready):
the state database, the vault, the identity provider's keys and every release.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def home() -> Path:
    path = Path(os.environ.get("SHIPREADY_HOME", ".shipready")).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Policy:
    """One policy, set by IT, that every app inherits."""

    # Models apps may call through the AI gateway, with price per 1M tokens (in, out) in USD.
    approved_models: dict[str, tuple[float, float]] = field(
        default_factory=lambda: {
            "claude-haiku-5-5": (1.0, 5.0),
            "claude-sonnet-5-5": (3.0, 15.0),
        }
    )
    # Requests for models that are not approved are routed to the cheapest approved model.
    default_model: str = "claude-haiku-5-5"
    # Monthly model budget for a new app, in USD.
    default_app_budget_usd: float = 25.0
    # Finance: invoices above this amount always need a person.
    approval_limit_inr: float = 500_000.0
    # Finance: allowed difference between invoice and PO unit price.
    price_tolerance: float = 0.01
    # Apps are private by default: only these groups can open a new app.
    default_groups: tuple[str, ...] = ()


POLICY = Policy()
