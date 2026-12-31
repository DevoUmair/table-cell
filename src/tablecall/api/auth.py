"""One shared staff password, and a signed cookie that lasts for a shift."""

from __future__ import annotations

import hmac
import time
from collections import deque

from fastapi import HTTPException, Request, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer

from ..settings import Settings

COOKIE = "tablecall_staff"
_MAX_AGE = 12 * 60 * 60
_MAX_FAILURES = 10
_FAILURE_WINDOW = 10 * 60


class StaffAuth:
    def __init__(self, settings: Settings) -> None:
        self._password = settings.staff_password.get_secret_value()
        secret = settings.session_secret.get_secret_value()
        if len(self._password) < 8 or len(secret) < 32:
            raise RuntimeError(
                "Set STAFF_PASSWORD (8 characters or more) and SESSION_SECRET (32 or more). "
                "`python scripts/make_env.py` writes a .env with random ones."
            )
        # The password is part of the key, so changing it signs everyone out.
        self._signer = URLSafeTimedSerializer(secret + self._password, salt="staff")
        self._secure = settings.secure_cookies
        self._failures: deque[float] = deque()

    def sign_in(self, password: str, response: Response) -> None:
        now = time.monotonic()
        while self._failures and now - self._failures[0] > _FAILURE_WINDOW:
            self._failures.popleft()
        # Counted for everyone together: behind a proxy, addresses are easy to get wrong.
        if len(self._failures) >= _MAX_FAILURES:
            raise HTTPException(429, "Too many wrong passwords. Try again in 10 minutes.")
        if not hmac.compare_digest(password.encode(), self._password.encode()):
            self._failures.append(now)
            raise HTTPException(401, "That password is not right.")
        response.set_cookie(
            COOKIE,
            self._signer.dumps("staff"),
            max_age=_MAX_AGE,
            httponly=True,
            secure=self._secure,
            samesite="strict",
        )

    def sign_out(self, response: Response) -> None:
        response.delete_cookie(COOKIE, httponly=True, secure=self._secure, samesite="strict")

    def __call__(self, request: Request) -> None:
        """FastAPI dependency: refuse a request without a valid cookie."""
        try:
            self._signer.loads(request.cookies.get(COOKIE, ""), max_age=_MAX_AGE)
        except BadSignature:
            raise HTTPException(401, "Please sign in.") from None
