"""Persistent sliding-window YouTube rate limiter and circuit breaker."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

MIN_INTER_VIDEO_DELAY_SEC = 25.0
METADATA_DELAY_RANGE_SEC = (2.5, 5.5)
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


class CircuitBreakerOpen(RateBudgetExceeded):
    """Raised when consecutive HTTP 429s trigger the 15-minute cooldown."""


class RateGuard:
    """Enforces hardcoded YouTube rate budgets persisted in rate_history.json."""

    def __init__(self, history_path: Path, min_delay: float = MIN_INTER_VIDEO_DELAY_SEC) -> None:
        self.history_path = history_path
        self.min_delay = max(float(min_delay), MIN_INTER_VIDEO_DELAY_SEC)
        self.session_requests = 0
        self.consecutive_429 = 0
        self.cooldown_until = 0.0
        self.timestamps: list[float] = self._load()

    def _load(self) -> list[float]:
        if not self.history_path.is_file():
            return []
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            now = time.time()
            cutoff = now - 3600.0
            max_valid = now + 60.0
            if isinstance(data, dict):
                cd = float(data.get("cooldown_until") or 0.0)
                self.cooldown_until = cd if cd <= now + COOLDOWN_ON_429_SEC + 60.0 else 0.0
                self.consecutive_429 = int(data.get("consecutive_429") or 0)
                raw_ts = data.get("timestamps") or []
                return [float(t) for t in raw_ts if cutoff <= float(t) <= max_valid]
            if isinstance(data, list):
                return [float(t) for t in data if cutoff <= float(t) <= max_valid]
            return []
        except (OSError, ValueError, TypeError):
            return []

    def _save(self) -> None:
        now = time.time()
        cutoff = now - 3600.0
        max_valid = now + 60.0
        self.timestamps = [t for t in self.timestamps if cutoff <= t <= max_valid]
        if self.cooldown_until <= now or self.cooldown_until > now + COOLDOWN_ON_429_SEC + 60.0:
            self.cooldown_until = 0.0
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamps": self.timestamps,
            "cooldown_until": self.cooldown_until,
            "consecutive_429": self.consecutive_429,
        }
        self.history_path.write_text(json.dumps(payload), encoding="utf-8")

    def check_budget(self) -> None:
        """Raise RateBudgetExceeded if cooldown, hourly, or session limits are active."""
        now = time.time()
        if self.cooldown_until > now + COOLDOWN_ON_429_SEC + 60.0:
            self.cooldown_until = 0.0
        if self.cooldown_until > now:
            remaining = max(1, int(self.cooldown_until - now))
            raise CircuitBreakerOpen(
                f"YouTube cooldown active ({remaining}s remaining). Resume later."
            )
        cutoff = now - 3600.0
        max_valid = now + 60.0
        self.timestamps = [t for t in self.timestamps if cutoff <= t <= max_valid]
        if len(self.timestamps) >= MAX_SUBTITLE_REQ_PER_HOUR:
            raise RateBudgetExceeded(
                f"Hourly subtitle budget reached ({MAX_SUBTITLE_REQ_PER_HOUR}/hr). Resume later."
            )
        if self.session_requests >= MAX_SUBTITLE_REQ_PER_SESSION:
            raise RateBudgetExceeded(
                f"Session subtitle cap reached ({MAX_SUBTITLE_REQ_PER_SESSION}/session)."
            )

    def record_youtube_ok(self) -> None:
        """Reset consecutive 429 counter after any successful YouTube response."""
        self.consecutive_429 = 0

    def record_request(self) -> None:
        self.timestamps.append(time.time())
        self.session_requests += 1
        self.consecutive_429 = 0
        self._save()

    def record_429(self) -> None:
        self.consecutive_429 += 1
        if self.consecutive_429 >= MAX_CONSECUTIVE_429:
            self.cooldown_until = time.time() + COOLDOWN_ON_429_SEC
            self.consecutive_429 = 0
            self._save()
            raise CircuitBreakerOpen(
                f"Hit {MAX_CONSECUTIVE_429} consecutive HTTP 429s; cooling down for {COOLDOWN_ON_429_SEC}s."
            )
        self._save()

    def wait_between_metadata_checks(self) -> float:
        total = random.uniform(*METADATA_DELAY_RANGE_SEC)
        time.sleep(total)
        return total

    def wait_between_videos(self) -> float:
        jitter = random.uniform(*JITTER_RANGE_SEC)
        total = self.min_delay + jitter
        time.sleep(total)
        return total
