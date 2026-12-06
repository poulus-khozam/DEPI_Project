"""Plain data types shared by all layers. No I/O, no framework imports."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

NOT_FOUND_MSG = "المعلومة غير موجودة في المصادر المضافة."


@dataclass(frozen=True)
class Hit:
    text: str
    distance: float
    source: str
    restricted: bool = False  # only people in the emergency room group may see it


@dataclass(frozen=True)
class CachedAnswer:
    answer: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class LLMResult:
    answer: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    remaining_requests: str | None = None
    remaining_tokens: str | None = None


@dataclass(frozen=True)
class UsageInfo:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    remaining_requests: str | None
    remaining_tokens: str | None
    session_tokens: int
    session_questions: int


class AnswerStatus(Enum):
    ANSWERED = "answered"
    CACHED = "cached"
    NOT_FOUND = "not_found"
    EMPTY_KB = "empty_kb"


@dataclass(frozen=True)
class Answer:
    status: AnswerStatus
    text: str = ""
    sources: tuple[str, ...] = ()
    usage: UsageInfo | None = None


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text, exactly as the model produced it


@dataclass(frozen=True)
class ChatTurn:
    """One model turn in a tool-calling conversation."""

    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    total_tokens: int = 0
