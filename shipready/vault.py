"""A small secret vault, scoped per app.

Values are encrypted at rest with a key that never leaves the shipready home.
Builders never see a value again once it is stored: apps receive secrets only
as environment variables injected into their own process at deploy time.
In a real company this would be backed by AWS Secrets Manager, GCP Secret
Manager or Azure Key Vault; the interface stays the same.
"""

from __future__ import annotations

import json
from pathlib import Path

from cryptography.fernet import Fernet

from . import config


class Vault:
    def __init__(self, root: Path | None = None):
        root = root or config.home()
        self.key_path = root / "vault.key"
        self.data_path = root / "vault.json"
        if not self.key_path.exists():
            self.key_path.write_bytes(Fernet.generate_key())
            self.key_path.chmod(0o600)
        self.f = Fernet(self.key_path.read_bytes())

    def _load(self) -> dict[str, dict[str, str]]:
        if not self.data_path.exists():
            return {}
        return json.loads(self.data_path.read_text())

    def _save(self, data: dict) -> None:
        self.data_path.write_text(json.dumps(data, indent=2))
        self.data_path.chmod(0o600)

    def put(self, app: str, name: str, value: str) -> None:
        data = self._load()
        data.setdefault(app, {})[name] = self.f.encrypt(value.encode()).decode()
        self._save(data)

    def get(self, app: str, name: str) -> str | None:
        token = self._load().get(app, {}).get(name)
        return self.f.decrypt(token.encode()).decode() if token else None

    def names(self, app: str) -> list[str]:
        return sorted(self._load().get(app, {}))

    def env_for(self, app: str) -> dict[str, str]:
        """Secrets for one app only, ready to inject into its process."""
        return {name: self.get(app, name) or "" for name in self.names(app)}
