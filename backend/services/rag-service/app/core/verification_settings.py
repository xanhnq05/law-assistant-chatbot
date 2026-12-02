"""Process-local B7 setting shared by the admin API and RAG pipeline."""
from threading import Lock

from app.core.config import VERIFICATION_ENABLED


class VerificationSettings:
    def __init__(self, default_enabled: bool) -> None:
        self.default_enabled = default_enabled
        self._enabled = default_enabled
        self._lock = Lock()

    def is_enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def set_enabled(self, enabled: bool) -> bool:
        """Apply the setting and indicate whether this call changed it."""
        with self._lock:
            changed = self._enabled != enabled
            self._enabled = enabled
            return changed


settings = VerificationSettings(VERIFICATION_ENABLED)
