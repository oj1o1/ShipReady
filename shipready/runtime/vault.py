"""Read a secret that the platform injected for this app."""

from __future__ import annotations

import os


class SecretNotBound(RuntimeError):
    pass


def get(name: str) -> str:
    value = os.environ.get(name)
    if value is None:
        raise SecretNotBound(
            f"Secret {name} isn't bound to this app. Ask IT to add it in the vault; "
            "never paste it into the code."
        )
    return value
