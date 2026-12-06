"""Persistent sliding-window YouTube rate limiter and circuit breaker."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

MIN_INTER_VIDEO_DELAY_SEC = 25.0
JITTER_RANGE_SEC = (3.0, 11.0)
MAX_SUBTITLE_REQ_PER_HOUR = 12
MAX_SUBTITLE_REQ_PER_SESSION = 35
PER_VIDEO_HARD_TIMEOUT_SEC = 120
SUBPROCESS_TIMEOUT_SEC = 45
COOLDOWN_ON_429_SEC = 900
MAX_CONSECUTIVE_429 = 2
EXIT_CODE_RATE_BUDGET = 75


class RateBudgetExceeded(Exception):
    """Raised when hourly or session YouTube subtitle budget is reached."""


class CircuitBreakerOpen(Exception):
    """Raised when consecutive HTTP 429s trigger the 15-minute cooldown."""


class RateGuard:
    """Enforces hardcoded YouTube rate budgets persisted in rate_history.json."""

    def __init__(self, history_path: Path, min_delay: float = MIN_INTER_VIDEO_DELAY_SEC) -> None:
        self.history_path = history_path
        self.min_delay = max(float(min_delay), MIN_INTER_VIDEO_DELAY_SEC)
        self.session_requests = 0
        self.consecutive_429 = 0
        self.timestamps: list[float] = self._load()

    def _load(self) -> list[float]:
        if not self.history_path.is_file():
            return []
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            cutoff = time.time() - 3600.0
            return [float(t) for t in data if float(t) >= cutoff]
        except (OSError, ValueError, TypeError):
            return []

    def _save(self) -> None:
        cutoff = time.time() - 3600.0
        self.timestamps = [t for t in self.timestamps if t >= cutoff]
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self.history_path.write_text(json.dumps(self.timestamps), encoding="utf-8")

    def check_budget(self) -> None:
        """Raise RateBudgetExceeded if hourly or session limits are reached."""
        now = time.time()
        cutoff = now - 3600.0
        self.timestamps = [t for t in self.timestamps if t >= cutoff]
        if len(self.timestamps) >= MAX_SUBTITLE_REQ_PER_HOUR:
            raise RateBudgetExceeded(
                f"Hourly subtitle budget reached ({MAX_SUBTITLE_REQ_PER_HOUR}/hr). Resume later."
            )
        if self.session_requests >= MAX_SUBTITLE_REQ_PER_SESSION:
            raise RateBudgetExceeded(
                f"Session subtitle cap reached ({MAX_SUBTITLE_REQ_PER_SESSION}/session)."
            )

    def record_request(self) -> None:
        self.timestamps.append(time.time())
        self.session_requests += 1
        self.consecutive_429 = 0
        self._save()

    def record_429(self) -> None:
        self.consecutive_429 += 1
        if self.consecutive_429 >= MAX_CONSECUTIVE_429:
            raise CircuitBreakerOpen(
                f"Hit {self.consecutive_429} consecutive HTTP 429s; cooling down for {COOLDOWN_ON_429_SEC}s."
            )

    def wait_between_videos(self) -> float:
        jitter = random.uniform(*JITTER_RANGE_SEC)
        total = self.min_delay + jitter
        time.sleep(total)
        return total
