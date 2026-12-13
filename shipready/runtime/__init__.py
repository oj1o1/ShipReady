"""The small library that transformed apps import.

    from shipready.runtime import vault, gateway, protect, add_healthz

It keeps apps free of secrets, model keys and sign-in code: the platform
injects all three at deploy time.
"""

from .auth import protect
from .health import add_healthz
from . import gateway, vault

__all__ = ["protect", "add_healthz", "gateway", "vault"]
