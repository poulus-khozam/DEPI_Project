from functools import wraps

from telegram import Update
from telegram.ext import ContextTypes

from app.services.identity import IdentityService


class AccessPolicy:
    """Who may use the bot.

    - Users in ALLOWED_USERS (administrators) are always allowed.
    - Everyone else must be a verified employee who is still on file and not retired.
    - Unverified users get the verification prompt instead of a silent ignore."""

    def __init__(self, admins: frozenset[int], identity: IdentityService, on_unverified) -> None:
        self._admins = admins
        self._identity = identity
        self._on_unverified = on_unverified

    async def check(self, update: Update) -> bool:
        user = update.effective_user
        if user is None:
            return False
        if user.id in self._admins:
            return True
        return await self._identity.is_active(user.id)

    def guard(self, handler, public: bool = False):
        """Wrap a handler. `public=True` skips the check (for /start and similar)."""

        @wraps(handler)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
            if public or await self.check(update):
                return await handler(update, context)
            await self._on_unverified(update, context)

        return wrapper
