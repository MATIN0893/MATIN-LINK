from __future__ import annotations

import keyring


class RelayCredentialStore:
    _service = "MATIN Desktop Commander Relay"

    def save(self, device_id: str, token: str) -> None:
        keyring.set_password(self._service, device_id, token)

    def load(self, device_id: str) -> str | None:
        return keyring.get_password(self._service, device_id)

    def delete(self, device_id: str) -> None:
        try:
            keyring.delete_password(self._service, device_id)
        except keyring.errors.PasswordDeleteError:
            pass
