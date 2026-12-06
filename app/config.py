"""Application settings, loaded once from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_VIDEO_URL = "https://www.youtube.com/watch?v=GsHkGf_F778"


def _video_url() -> str:
    """Intro video shown next to the verify button. VIDEO_URL= (empty) turns the button off."""
    url = os.getenv("VIDEO_URL", DEFAULT_VIDEO_URL).strip()
    return url if url.startswith("https://") else ""


REQUIRED_VARS = ("TELEGRAM_BOT_TOKEN", "GOOGLE_API_KEY", "GROQ_API_KEY")


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    groq_model: str
    embedding_model: str
    persist_dir: str
    shifts_db_path: str
    timezone: str
    max_file_mb: int
    chunk_size: int
    chunk_overlap: int
    score_threshold: float
    cache_threshold: float
    top_k: int
    log_prompts: bool
    allowed_users: frozenset[int]
    emergency_group_ids: frozenset[int]
    admin_log_chat_id: int
    form_group_id: int
    emp_csv_path: str
    uploader_empno: str
    bootstrap_empno: str
    bootstrap_name: str
    bootstrap_nid: str
    verify_form_url: str
    reception_roster_path: str
    agent_for_all: bool = False
    video_url: str = ""
    empno_lock_minutes: int = 60
    otp_api_key: str = ""  # empty = the OTP API is off
    otp_api_host: str = "0.0.0.0"
    otp_api_port: int = 8080

    @classmethod
    def from_env(cls) -> "Settings":
        for var in REQUIRED_VARS:
            if not os.getenv(var):
                raise ValueError(f"المتغير {var} غير موجود في ملف البيئة")

        if 0 < len(os.getenv("OTP_API_KEY", "").strip()) < 24:
            raise ValueError("OTP_API_KEY قصير: استخدم مفتاحاً عشوائياً لا يقل عن 24 حرفاً")

        verify_url = os.getenv("VERIFY_FORM_URL", "")
        if verify_url and not verify_url.startswith("https://"):
            raise ValueError("VERIFY_FORM_URL يجب أن يبدأ بـ https:// (تليجرام لا يقبل غيره)")

        allowed = frozenset(
            int(x)
            for x in os.getenv("ALLOWED_USERS", "").split(",")
            if x.strip().isdigit()
        )

        def _ids(raw: str) -> frozenset[int]:
            return frozenset(int(x) for x in raw.split(",") if x.strip().lstrip("-").isdigit())

        return cls(
            telegram_bot_token=os.environ["TELEGRAM_BOT_TOKEN"],
            groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
            embedding_model=os.getenv("EMBEDDING_MODEL", "gemini-embedding-001"),
            persist_dir=os.getenv("CHROMA_DIR", "/app/chroma_db"),
            shifts_db_path=os.getenv("SHIFTS_DB", "generated/shifts.db"),
            timezone=os.getenv("TIMEZONE", "Africa/Cairo"),
            max_file_mb=int(os.getenv("MAX_FILE_MB", "15")),
            chunk_size=int(os.getenv("CHUNK_SIZE", "800")),
            chunk_overlap=int(os.getenv("CHUNK_OVERLAP", "100")),
            score_threshold=float(os.getenv("SCORE_THRESHOLD", "0.45")),
            cache_threshold=float(os.getenv("CACHE_THRESHOLD", "0.10")),
            top_k=int(os.getenv("TOP_K", "6")),
            log_prompts=os.getenv("LOG_PROMPTS", "1") == "1",
            allowed_users=allowed,
            emergency_group_ids=_ids(os.getenv("EMERGENCY_GROUP_IDS", "")),
            admin_log_chat_id=int(os.getenv("ADMIN_LOG_CHAT_ID", "0") or 0),
            form_group_id=int(os.getenv("FORM_GROUP_ID", "0") or 0),
            emp_csv_path=os.getenv("EMP_CSV_PATH", "generated/emp.csv"),
            uploader_empno=os.getenv("UPLOADER_EMPNO", ""),
            bootstrap_empno=os.getenv("BOOTSTRAP_EMPNO", ""),
            bootstrap_name=os.getenv("BOOTSTRAP_NAME", ""),
            bootstrap_nid=os.getenv("BOOTSTRAP_NID", ""),
            verify_form_url=os.getenv("VERIFY_FORM_URL", ""),
            reception_roster_path=os.getenv("RECEPTION_ROSTER", "generated/reception_roster.csv"),
            empno_lock_minutes=int(os.getenv("EMPNO_LOCK_MINUTES", "60") or 60),
            agent_for_all=os.getenv("AGENT_FOR_ALL", "0") == "1",
            video_url=_video_url(),
            otp_api_key=os.getenv("OTP_API_KEY", "").strip(),
            otp_api_host=os.getenv("OTP_API_HOST", "0.0.0.0").strip() or "0.0.0.0",
            otp_api_port=int(os.getenv("OTP_API_PORT", "8080") or 8080),
        )
