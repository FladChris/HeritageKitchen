import time
from collections import defaultdict
from threading import Lock

from fastapi import HTTPException, Request, status

from app.core.config import settings

IMPORT_RATE_LIMIT_MAX_ATTEMPTS = 10
IMPORT_RATE_LIMIT_WINDOW_SECONDS = 60

_attempts_by_ip: dict[str, list[float]] = defaultdict(list)
_imports_by_user: dict[int, list[float]] = defaultdict(list)
_attempts_lock = Lock()


def _record_attempt(
    attempts: list[float], *, max_attempts: int, window_seconds: int, detail: str
) -> None:
    now = time.monotonic()
    with _attempts_lock:
        attempts[:] = [attempt for attempt in attempts if now - attempt < window_seconds]
        if len(attempts) >= max_attempts:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail)
        attempts.append(now)


def enforce_login_rate_limit(request: Request) -> None:
    client_ip = request.client.host if request.client else "unknown"
    _record_attempt(
        _attempts_by_ip[client_ip],
        max_attempts=settings.login_rate_limit_max_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
        detail="Too many login attempts. Please try again later.",
    )


def enforce_import_rate_limit(user_id: int) -> None:
    _record_attempt(
        _imports_by_user[user_id],
        max_attempts=IMPORT_RATE_LIMIT_MAX_ATTEMPTS,
        window_seconds=IMPORT_RATE_LIMIT_WINDOW_SECONDS,
        detail="Too many recipe imports. Please try again later.",
    )
