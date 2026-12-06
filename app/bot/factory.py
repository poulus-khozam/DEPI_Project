"""Builds the Telegram Application and wires handlers to services."""
import json
import logging
import re

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.api.otp_server import OtpApiServer
from app.bot.access import AccessPolicy
from app.bot.handlers.agent import CALLBACK_PREFIX, AgentHandlers
from app.bot.handlers.basic import BasicHandlers
from app.bot.handlers.identity import VIDEO_BUTTON_TEXT, IdentityHandlers
from app.bot.mirror import ConversationMirror, MirroredBot
from app.bot.handlers.documents import DocumentHandlers
from app.bot.handlers.questions import QuestionHandlers
from app.bot.handlers.reception import ReceptionHandlers
from app.bot.handlers.tasks import TaskHandlers
from app.container import Container
from app.services.otp_service import OtpService

log = logging.getLogger("rag-bot")


async def _on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.error("Unhandled error", exc_info=context.error)


def build_application(c: Container) -> Application:
    s = c.settings
    identity_handlers = IdentityHandlers(c.identity, s.allowed_users, s.verify_form_url, s.video_url)
    policy = AccessPolicy(s.allowed_users, c.identity, identity_handlers.on_unverified)
    guard = policy.guard

    basic = BasicHandlers(c.knowledge, s.emergency_group_ids, c.identity, s.form_group_id)
    mirror = ConversationMirror(s.admin_log_chat_id, policy.check, c.identity.profile)
    documents = DocumentHandlers(
        c.knowledge, c.parsers, s.max_file_mb, s.emergency_group_ids, s.form_group_id
    )
    questions = QuestionHandlers(c.qa, s.form_group_id, c.reception, mirror)
    reception_files = ReceptionHandlers(c.reception)
    tasks = TaskHandlers(c.tasks, s.form_group_id)
    agent = AgentHandlers(
        c.agent, c.pending_sends, policy.check, s.admin_log_chat_id, s.form_group_id, s.agent_for_all
    )

    async def on_web_app_entry(update, context):
        # The verification form is the only web app the bot accepts.
        try:
            payload = json.loads(update.message.web_app_data.data)
        except (ValueError, TypeError):
            return
        if isinstance(payload, dict) and payload.get("form") == "verify":
            return await identity_handlers.on_verify_submit(update, context, payload)

    async def on_text(update, context):
        if await tasks.try_continue(update):
            return
        if agent.handles(update):
            return await agent.on_text(update, context)
        await questions.on_question(update, context)

    async def _trusted_user(user_id: int) -> bool:
        return user_id in s.allowed_users or await c.identity.is_active(user_id)

    bot = MirroredBot(s.telegram_bot_token, s.admin_log_chat_id, _trusted_user, mirror)
    otp_server: OtpApiServer | None = None
    if s.otp_api_key:
        otp = OtpService(c.employees, lambda telegram_id, text: bot.send_message(telegram_id, text))
        otp_server = OtpApiServer(otp, s.otp_api_key, s.otp_api_host, s.otp_api_port)
    else:
        log.info("OTP API is off (OTP_API_KEY is empty)")

    async def _start_api(_app: Application) -> None:
        if otp_server:
            await otp_server.start()

    async def _stop_api(_app: Application) -> None:
        if otp_server:
            await otp_server.stop()

    app = Application.builder().bot(bot).post_init(_start_api).post_shutdown(_stop_api).build()

    async def _notify_admins(text: str) -> None:
        if s.admin_log_chat_id:
            await bot.send_message(s.admin_log_chat_id, text)

    c.identity.set_notifier(_notify_admins)
    app.add_error_handler(_on_error)

    # استمارة التحقق من الهوية فقط
    app.add_handler(
        MessageHandler(filters.StatusUpdate.WEB_APP_DATA, on_web_app_entry)
    )

    # Intro video button: must come before the generic text handler and skips the access check
    app.add_handler(
        MessageHandler(filters.Regex(f"^{re.escape(VIDEO_BUTTON_TEXT)}$"), identity_handlers.on_video)
    )

    # RAG
    # Runs first (group -1) and does not stop other handlers: copies private chats to admins.
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE, mirror.on_incoming), group=-1
    )
    app.add_handler(CommandHandler("start", guard(basic.start)))
    app.add_handler(CommandHandler("chatid", guard(basic.chatid)))
    app.add_handler(CommandHandler("add", guard(basic.add)))
    app.add_handler(CommandHandler("status", guard(basic.status)))
    app.add_handler(CommandHandler("clear", guard(basic.clear)))
    app.add_handler(CommandHandler("task", guard(tasks.start)))
    app.add_handler(CommandHandler("cancel", guard(tasks.cancel)))
    app.add_handler(CommandHandler("agent", guard(agent.on_command)))
    app.add_handler(CallbackQueryHandler(agent.on_callback, pattern=rf"^{CALLBACK_PREFIX}:"))
    async def on_document(update, context):
        # Employee file goes to the identity store; other files go to the knowledge base.
        if update.effective_chat.type == "private" and await identity_handlers.can_upload(update):
            name = (update.message.document.file_name or "").lower()
            if name.endswith(".csv"):
                # A reception roster (group,name,phone) goes to the database; anything else is the employee file.
                if await reception_files.try_upload(update):
                    return
                return await identity_handlers.on_employee_file(update, context)
        return await documents.on_document(update, context)

    app.add_handler(MessageHandler(filters.Document.ALL, guard(on_document)))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, guard(on_text))
    )
    return app


def run(c: Container) -> None:
    app = build_application(c)
    log.info(
        "Bot started (model=%s, threshold=%s)",
        c.settings.groq_model,
        c.settings.score_threshold,
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)
