"""Multi-step tasks: the LLM decides what is still missing, the bot asks the user
one question at a time, and produces the final result once the data is complete.

Generic on purpose: no per-situation commands. Any instruction can go through it."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field

from app.domain.interfaces import LLM, Embedder, KnowledgeBase
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.services.date_resolver import resolve_relative_dates, today_line
from app.services.prompt_audit import PromptAuditor
from app.services.retrieval import search_scoped, total_count

log = logging.getLogger("rag-bot")

MAX_STEPS = 8  # after this many turns the model must finish with what it has

PROMPT = """أنت مساعد عمليات. مهمتك تنفيذ الطلب التالي بالاعتماد على السياق المرفق والإجابات التي قدمها المستخدم.

@@TODAY@@

الطلب:
@@INSTRUCTION@@

إجابات المستخدم حتى الآن:
@@ANSWERS@@

السياق من قاعدة المعرفة:
@@CONTEXT@@

القواعد:
@@RULES@@
- إذا ورد في الطلب تاريخ بين قوسين بعد كلمة نسبية مثل اليوم أو أمس فاعتمد ذلك التاريخ.
- أعد الرد بصيغة JSON فقط دون أي نص إضافي أو علامات markdown، بالشكل:
{"done": true أو false, "message": "..."}
حيث message هو السؤال إذا كان done=false، أو النتيجة النهائية كاملة إذا كان done=true.
"""

RULES_ASK = """- إذا كانت معلومة ضرورية لتنفيذ الطلب مفقودة من السياق والإجابات، اطرح سؤالاً واحداً فقط واضحاً ومحدداً بالعربية، ولا تخمّن البيانات.
- إذا توفرت كل المعلومات اللازمة، نفّذ الطلب واكتب النتيجة النهائية."""

RULES_FINAL = """- لا تطرح أي سؤال. نفّذ الطلب الآن بأفضل ما هو متوفر، وأشر صراحة إلى أي بيانات ناقصة في النتيجة."""


@dataclass
class _Task:
    instruction: str
    answers: list[tuple[str, str]] = field(default_factory=list)  # (question, answer)
    pending_question: str = ""
    steps: int = 0


@dataclass(frozen=True)
class TaskTurn:
    done: bool
    text: str


def _parse(raw: str) -> tuple[bool, str]:
    """Returns (done, message). Falls back to treating raw text as a question."""
    cleaned = re.sub(r"```(?:json)?", "", raw, flags=re.IGNORECASE).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(cleaned[start : end + 1])
            return bool(data.get("done")), str(data.get("message", "")).strip()
        except (json.JSONDecodeError, AttributeError):
            pass
    return False, cleaned


class TaskService:
    def __init__(
        self,
        llm: LLM,
        embedder: Embedder,
        kb: KnowledgeBase,
        top_k: int,
        auditor: PromptAuditor,
        tz: ZoneInfo,
    ) -> None:
        self._tz = tz
        self._llm = llm
        self._embedder = embedder
        self._kb = kb
        self._top_k = top_k
        self._auditor = auditor
        self._tasks: dict[int, _Task] = {}

    def is_active(self, chat_id: int) -> bool:
        return chat_id in self._tasks

    def cancel(self, chat_id: int) -> bool:
        return self._tasks.pop(chat_id, None) is not None

    async def start(self, chat_id: int, instruction: str, allow_restricted: bool = False) -> TaskTurn:
        today = datetime.now(self._tz).date()
        task = _Task(instruction=resolve_relative_dates(instruction, today).text)
        self._tasks[chat_id] = task
        return await self._step(chat_id, task, allow_restricted)

    async def reply(self, chat_id: int, text: str, allow_restricted: bool = False) -> TaskTurn:
        task = self._tasks[chat_id]
        today = datetime.now(self._tz).date()
        task.answers.append(
            (task.pending_question, resolve_relative_dates(text, today).text)
        )
        return await self._step(chat_id, task, allow_restricted)

    async def _step(self, chat_id: int, task: _Task, allow_restricted: bool = False) -> TaskTurn:
        task.steps += 1
        force_final = task.steps >= MAX_STEPS
        context = await self._retrieve(chat_id, task, allow_restricted)
        today = datetime.now(self._tz).date()
        prompt = self._build_prompt(task, context, force_final, today)
        result = await self._llm.complete(prompt)
        done, message = _parse(result.answer)
        finished = done or force_final

        if finished:
            message = message or "لم أستطع إكمال المهمة بالبيانات المتوفرة."
            self._tasks.pop(chat_id, None)
            turn = TaskTurn(True, message)
        else:
            task.pending_question = message
            turn = TaskTurn(False, message)

        self._auditor.log_task_step(
            chat_id, task.steps, task.instruction, prompt,
            result.answer, finished, turn.text,
        )
        return turn

    async def _retrieve(self, chat_id: int, task: _Task, allow_restricted: bool = False) -> str:
        query = " ".join([task.instruction, *(a for _, a in task.answers)])
        total = await asyncio.to_thread(total_count, self._kb, chat_id)
        if total == 0:
            return "لا توجد معلومات محفوظة."
        vec = await asyncio.to_thread(self._embedder.embed_query, query)
        hits = await asyncio.to_thread(
            search_scoped, self._kb, chat_id, vec, self._top_k, allow_restricted
        )
        return "\n\n".join(h.text for h in hits) or "لا توجد معلومات ذات صلة."

    @staticmethod
    def _build_prompt(
        task: _Task, context: str, force_final: bool, today: date
    ) -> str:
        answers = (
            "\n".join(f"- {q} ← {a}" for q, a in task.answers) or "لا توجد بعد."
        )
        rules = RULES_FINAL if force_final else RULES_ASK
        return (
            PROMPT.replace("@@TODAY@@", today_line(today))
            .replace("@@INSTRUCTION@@", task.instruction)
            .replace("@@ANSWERS@@", answers)
            .replace("@@CONTEXT@@", context)
            .replace("@@RULES@@", rules)
        )
