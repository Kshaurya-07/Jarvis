"""Per-user quick-action shortcuts (Piece 27).

A shortcut is a short label plus the full prompt text it expands to —
a saved prompt the user can tap instead of typing. Stored per user in
the same pattern as reminders: one JSON list per user
(``data/users/<ns>/shortcuts.json`` in file mode) and the
``jarvis_shortcuts`` table in Postgres mode. Isolation is structural —
every read/write is scoped to the signed-in user's namespace, exactly
like reminders/notes.

Cap: 20 shortcuts per user. Creating the 21st raises ValueError with
the message the API turns into a 422 — never a silent drop.
"""
import datetime
import json
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.core.config import settings

# Piece 27: max saved shortcuts per user. Enforced in storage (both
# backends), so no caller — API or tool — can bypass it.
MAX_SHORTCUTS_PER_USER = 20
SHORTCUTS_CAP_MESSAGE = "You can save up to 20 shortcuts"


class Shortcut(BaseModel):
    """Model representing one locally stored shortcut."""
    id: str
    label: str
    prompt: str
    created_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )


class ShortcutsStorage:
    """Thread-safe, local JSON storage manager for user shortcuts."""

    def __init__(self, file_path: Optional[Path] = None):
        self.file_path = file_path or settings.SHORTCUTS_FILE

    def _load_raw(self) -> List[Dict[str, Any]]:
        if not self.file_path.exists():
            return []
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_raw(self, shortcuts: List[Dict[str, Any]]) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.file_path, "w", encoding="utf-8") as f:
            json.dump(shortcuts, f, indent=2, ensure_ascii=False)

    def list_all(self) -> List[Shortcut]:
        """All shortcuts, in creation order (oldest first)."""
        raw = self._load_raw()
        results: List[Shortcut] = []
        for item in raw:
            try:
                results.append(Shortcut(**item))
            except Exception:
                continue
        return results

    def get_by_id(self, shortcut_id: str) -> Optional[Shortcut]:
        raw = self._load_raw()
        for item in raw:
            if item.get("id") == shortcut_id:
                try:
                    return Shortcut(**item)
                except Exception:
                    return None
        return None

    def add(self, label: str, prompt: str) -> Shortcut:
        """Create a shortcut. Raises ValueError when the 20-per-user cap
        is already reached — the caller turns that into a 422."""
        raw = self._load_raw()
        if len(raw) >= MAX_SHORTCUTS_PER_USER:
            raise ValueError(SHORTCUTS_CAP_MESSAGE)
        shortcut = Shortcut(
            id=f"sc_{secrets.token_hex(4)}",
            label=label.strip(),
            prompt=prompt.strip(),
        )
        raw.append(shortcut.model_dump())
        self._save_raw(raw)
        return shortcut

    def delete(self, shortcut_id: str) -> bool:
        raw = self._load_raw()
        initial_len = len(raw)
        filtered = [item for item in raw if item.get("id") != shortcut_id]
        if len(filtered) < initial_len:
            self._save_raw(filtered)
            return True
        return False


shortcuts_storage = ShortcutsStorage()
