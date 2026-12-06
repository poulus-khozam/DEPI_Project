"""Checks whether a person belongs to the group that is allowed to fill the forms."""
from __future__ import annotations

import logging
import time

log = logging.getLogger("rag-bot")

MEMBER_STATUSES = {"creator", "administrator", "member"}
NOT_MEMBER_TEXT = "هذه الاستمارة متاحة لأعضاء مجموعة Npc_Emergency_room فقط."


CACHE_SECONDS = 60  # questions are frequent: avoid asking Telegram every time
_cache: dict[tuple[int, int], tuple[float, bool]] = {}


async def is_form_member(bot, group_id: int, user_id: int | None) -> bool:
    if not group_id or not user_id:
        if not group_id:
            log.warning("FORM_GROUP_ID is not set: all form access is denied")
        return False
    key = (group_id, user_id)
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        member = await bot.get_chat_member(chat_id=group_id, user_id=user_id)
        result = member.status in MEMBER_STATUSES
    except Exception as e:  # not a member, or the bot is not in the group
        log.info("membership check failed for %s: %s", user_id, e)
        return False  # errors are not cached: a temporary failure must not lock people out
    _cache[key] = (time.monotonic(), result)
    return result
