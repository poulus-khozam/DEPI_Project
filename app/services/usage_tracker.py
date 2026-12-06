class UsageTracker:
    """Keeps per-chat token totals for the running process."""

    def __init__(self) -> None:
        self._totals: dict[int, dict[str, int]] = {}

    def record(self, chat_id: int, tokens: int) -> tuple[int, int]:
        """Returns (session_tokens, session_questions) after recording."""
        tot = self._totals.setdefault(chat_id, {"questions": 0, "tokens": 0})
        tot["questions"] += 1
        tot["tokens"] += tokens
        return tot["tokens"], tot["questions"]
