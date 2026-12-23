import datetime

from bmo.storage import load_json, update_json
from bmo.log import get_log

log = get_log("NOTES")


# ─── Notes & Reminders ────────────────────────────────────────────────────────
class NotesSkill:
    """Lightweight notes stored in the same memory.json used by BMOMemory."""

    KEY = "notes"

    def __init__(self, memory_file):
        self._path = memory_file

    def _load(self):
        return load_json(self._path, {})

    def _change(self, edit):
        """Run edit(the list of notes) and save. Returns what edit() says."""
        try:
            return update_json(self._path, lambda data: edit(data.setdefault(self.KEY, [])), {})
        except Exception as e:
            log.warning(f"Save error: {e}")
            return "I couldn't save that, sorry. Check my logs."

    def add(self, text):
        text = text.strip()
        if not text:
            return "I didn't catch what to remember. Try again."

        def edit(notes):
            notes.append({"text": text, "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")})
            return f"Got it! I've noted: {text}"
        return self._change(edit)

    def list_notes(self):
        notes = self._load().get(self.KEY, [])
        if not notes:
            return "You have no notes saved yet."
        items = [f"{i+1}. {n['text']}" for i, n in enumerate(notes)]
        return "Here are your notes: " + ". ".join(items) + "."

    def delete(self, index):
        """Delete by 1-based index."""
        def edit(notes):
            if not notes:
                return "You have no notes to delete."
            if index < 1 or index > len(notes):
                return f"I only have {len(notes)} note{'s' if len(notes) != 1 else ''}. Which one?"
            return f"Deleted note {index}: {notes.pop(index - 1)['text']}"
        return self._change(edit)

    def clear_all(self):
        def edit(notes):
            count = len(notes)
            notes.clear()
            return f"Cleared all {count} note{'s' if count != 1 else ''}."
        return self._change(edit)

    def find(self, keyword):
        notes = self._load().get(self.KEY, [])
        matches = [n for n in notes if keyword.lower() in n["text"].lower()]
        if not matches:
            return f"No notes found containing '{keyword}'."
        items = [f"{i+1}. {n['text']}" for i, n in enumerate(matches)]
        return "Found: " + ". ".join(items) + "."
