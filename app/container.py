"""Composition root: the only place that knows which concrete classes are used."""
from __future__ import annotations

from dataclasses import dataclass
from zoneinfo import ZoneInfo

from app.config import Settings
from app.infrastructure.chroma_store import (
    ChromaAnswerCache,
    ChromaKnowledgeBase,
    create_client,
)
from app.infrastructure.gemini_embedder import GeminiEmbedder
from app.infrastructure.groq_llm import GroqLLM
from app.parsing.chunker import TextChunker
from app.parsing.csv_parser import CsvParser
from app.parsing.pdf_parser import PdfParser
from app.parsing.registry import ParserRegistry
from app.parsing.text_parser import TextParser
from app.infrastructure.sqlite_identity_repository import SqliteIdentityRepository
from app.services.agent_service import AgentService, PendingSends
from app.services.employee_lookup import EmployeeLookup
from app.services.identity import EmployeeDirectory, IdentityService
from app.services.knowledge_service import KnowledgeService
from app.services.otp_service import OtpService
from app.services.prompt_audit import PromptAuditor
from app.infrastructure.sqlite_reception_repository import SqliteContactsRepository
from app.services.reception_service import ReceptionService
from app.services.qa_service import QAService
from app.services.task_service import TaskService
from app.services.usage_tracker import UsageTracker


@dataclass(frozen=True)
class Container:
    settings: Settings
    knowledge: KnowledgeService
    qa: QAService
    parsers: ParserRegistry
    tasks: TaskService
    identity: IdentityService
    reception: ReceptionService
    agent: AgentService
    pending_sends: PendingSends
    employees: EmployeeLookup


def build_container(settings: Settings) -> Container:
    chroma = create_client(settings.persist_dir)
    kb = ChromaKnowledgeBase(chroma)
    cache = ChromaAnswerCache(chroma)
    embedder = GeminiEmbedder(settings.embedding_model)
    llm = GroqLLM(settings.groq_model)
    chunker = TextChunker(settings.chunk_size, settings.chunk_overlap)

    auditor = PromptAuditor(settings.log_prompts, settings.groq_model)
    tz = ZoneInfo(settings.timezone)
    knowledge = KnowledgeService(embedder, kb, cache, chunker)
    qa = QAService(
        embedder=embedder,
        kb=kb,
        cache=cache,
        llm=llm,
        usage=UsageTracker(),
        auditor=auditor,
        top_k=settings.top_k,
        score_threshold=settings.score_threshold,
        cache_threshold=settings.cache_threshold,
        tz=tz,
    )
    parsers = ParserRegistry([PdfParser(chunker), TextParser(chunker), CsvParser()])

    tasks = TaskService(llm, embedder, kb, settings.top_k, auditor, tz)

    bootstrap = (
        (settings.bootstrap_empno, settings.bootstrap_name, settings.bootstrap_nid)
        if settings.bootstrap_empno and settings.bootstrap_nid
        else None
    )
    identity = IdentityService(
        EmployeeDirectory(settings.shifts_db_path, settings.emp_csv_path),
        SqliteIdentityRepository(settings.shifts_db_path),
        tz,
        bootstrap=bootstrap,
        uploader_empno=settings.uploader_empno,
        lock_minutes=settings.empno_lock_minutes,
    )

    reception = ReceptionService(SqliteContactsRepository(settings.shifts_db_path), tz)

    pending_sends = PendingSends()
    employees = EmployeeLookup(settings.shifts_db_path)
    agent = AgentService(
        llm,
        embedder,
        kb,
        reception,
        employees,
        pending_sends,
        top_k=settings.top_k,
        score_threshold=settings.score_threshold,
        tz=tz,
    )

    return Container(
        settings, knowledge, qa, parsers, tasks, identity, reception, agent, pending_sends, employees
    )
