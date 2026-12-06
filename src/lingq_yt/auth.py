"""Out-of-repo credential and data directory management with OpSec enforcement."""

from __future__ import annotations

import os
import platform
import stat
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class AuthMode(str, Enum):
    NONE = "none"
    COOKIES_FILE = "cookies-file"
    FIREFOX_ISOLATED = "firefox-isolated"


def default_data_dir() -> Path:
    """Return OS-standard external user config/data directory for lingq-yt."""
    if platform.system() == "Windows":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "lingq-yt"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(xdg) if xdg else Path.home() / ".config"
    return base_dir / "lingq-yt"


def find_git_root(start: Path | None = None) -> Path | None:
    """Return the Git repository root if inside one, else None."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(start or Path.cwd()),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip()).resolve()
    except (subprocess.SubprocessError, OSError):
        pass
    return None


def assert_outside_git_repo(
    secret_path: Path,
    allow_insecure_local_secrets: bool = False,
) -> None:
    """Refuse to load secrets located inside a Git repository unless explicitly allowed."""
    if allow_insecure_local_secrets:
        return
    git_root = find_git_root(secret_path.parent if secret_path.parent.exists() else None)
    if not git_root:
        return
    resolved = secret_path.resolve()
    try:
        resolved.relative_to(git_root)
    except ValueError:
        return
    raise PermissionError(
        f"Refusing to load secret inside Git repository ({secret_path.name}). "
        f"Move it to {default_data_dir()} or pass --allow-insecure-local-secrets."
    )


def check_posix_permissions(path: Path) -> None:
    """Warn/enforce 0600 permissions on POSIX for secret files."""
    if platform.system() == "Windows" or not path.exists():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise PermissionError(
            f"Secret file {path.name} has overly permissive mode {oct(mode)}; run chmod 600."
        )


@dataclass
class AuthConfig:
    mode: AuthMode = AuthMode.NONE
    cookies_file: Path | None = None
    firefox_profile: str | None = None
    lingq_api_key: str | None = None
    yt_api_key: str | None = None


def load_auth_config(
    data_dir: Path,
    auth_mode: str = "none",
    cookies_file: Path | None = None,
    firefox_profile: str | None = None,
    lingq_api_key: str | None = None,
    yt_api_key: str | None = None,
    allow_insecure_local_secrets: bool = False,
) -> AuthConfig:
    """Load credentials exclusively from env vars or external data_dir."""
    mode = AuthMode(auth_mode)
    resolved_cookies: Path | None = None
    if mode == AuthMode.COOKIES_FILE:
        candidate = cookies_file or (data_dir / "cookies.txt")
        if not candidate.is_file():
            raise FileNotFoundError(f"Cookies file not found: {candidate}")
        assert_outside_git_repo(candidate, allow_insecure_local_secrets)
        check_posix_permissions(candidate)
        resolved_cookies = candidate
    elif mode == AuthMode.FIREFOX_ISOLATED and not firefox_profile:
        raise ValueError("--firefox-profile is required when auth mode is firefox-isolated")

    lq_key = (lingq_api_key or os.environ.get("LINGQ_API_KEY") or "").strip() or None
    if not lq_key:
        lq_file = data_dir / "lingq_api_key.txt"
        if lq_file.is_file():
            assert_outside_git_repo(lq_file, allow_insecure_local_secrets)
            lq_key = lq_file.read_text(encoding="utf-8").strip() or None

    yt_key = (yt_api_key or os.environ.get("YOUTUBE_API_KEY") or "").strip() or None
    if not yt_key:
        yt_file = data_dir / "youtube_api_key.txt"
        if yt_file.is_file():
            assert_outside_git_repo(yt_file, allow_insecure_local_secrets)
            yt_key = yt_file.read_text(encoding="utf-8").strip() or None

    return AuthConfig(
        mode=mode,
        cookies_file=resolved_cookies,
        firefox_profile=firefox_profile,
        lingq_api_key=lq_key,
        yt_api_key=yt_key,
    )
