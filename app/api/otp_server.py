"""HTTP endpoint the company website calls to send an OTP through the bot.

    POST /api/otp
    X-API-Key: <OTP_API_KEY>            (or Authorization: Bearer <OTP_API_KEY>)
    {"empno": "12345", "otp": "123456"}

The website sends only the employee number and the 6-digit code; the message text is fixed in
the bot ("بوابة النصر للبترول OTP: <code>") and cannot be changed by the caller.
The reply body is always exactly `ok` or `can not send`; the HTTP status says why it failed
(400 bad request, 401 bad key, 404 employee not registered, 429 too many, 502 Telegram failed).
Run it behind an HTTPS reverse proxy: the key and the codes must not cross the internet in clear."""
from __future__ import annotations

import hmac
import logging

from aiohttp import web

from app.services.otp_service import OtpResult, OtpService

log = logging.getLogger("rag-bot")

OK_BODY = "ok"
FAIL_BODY = "can not send"
MAX_BODY_BYTES = 1024

_STATUS = {
    OtpResult.SENT: 200,
    OtpResult.BAD_OTP: 400,
    OtpResult.BAD_EMPNO: 400,
    OtpResult.NOT_REGISTERED: 404,
    OtpResult.RATE_LIMITED: 429,
    OtpResult.DELIVERY_FAILED: 502,
}


def _reply(status: int) -> web.Response:
    return web.Response(text=OK_BODY if status == 200 else FAIL_BODY, status=status, content_type="text/plain")


def _key_matches(request: web.Request, key: str) -> bool:
    given = request.headers.get("X-API-Key", "")
    if not given:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            given = auth[7:].strip()
    return hmac.compare_digest(given.encode("utf-8"), key.encode("utf-8"))


def build_app(service: OtpService, api_key: str) -> web.Application:
    async def handle(request: web.Request) -> web.Response:
        if not _key_matches(request, api_key):
            log.warning("otp api: rejected request with a wrong key")
            return _reply(401)
        try:
            if request.content_type == "application/json":
                data = await request.json()
            else:
                data = await request.post()
        except Exception:
            return _reply(400)
        if not hasattr(data, "get"):
            return _reply(400)
        result = await service.send_otp(str(data.get("empno", "")), str(data.get("otp", "")))
        log.info("otp api: result=%s", result.value)  # never the code or the message
        return _reply(_STATUS[result])

    app = web.Application(client_max_size=MAX_BODY_BYTES)
    app.router.add_post("/api/otp", handle)
    return app


class OtpApiServer:
    def __init__(self, service: OtpService, api_key: str, host: str, port: int) -> None:
        self._app = build_app(service, api_key)
        self._host = host
        self._port = port
        self._runner: web.AppRunner | None = None

    async def start(self) -> None:
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self._host, self._port).start()
        log.info("OTP API listening on %s:%s", self._host, self._port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
