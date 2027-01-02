"""Title-first language locking, Latin-script scoring, and LingQ fallback routing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

NON_LINGQ_FALLBACK_MAP: dict[str, tuple[str, str]] = {
    "eu": ("es", "Basque -> Spanish"),
    "gl": ("pt", "Galician -> Portuguese"),
    "ast": ("es", "Asturian -> Spanish"),
    "oc": ("fr", "Occitan -> French"),
    "co": ("it", "Corsican -> Italian"),
    "scn": ("it", "Sicilian -> Italian"),
    "yi": ("he", "Yiddish -> Hebrew"),
    "az": ("tr", "Azerbaijani -> Turkish"),
    "kk": ("ru", "Kazakh -> Russian"),
    "uz": ("tr", "Uzbek -> Turkish"),
}

_STOPWORDS: dict[str, set[str]] = {
    "es": {"el", "la", "los", "las", "de", "del", "que", "con", "por", "para", "como", "qué", "cómo", "en", "una"},
    "pt": {"os", "as", "do", "da", "dos", "das", "não", "nao", "com", "para", "como", "em", "uma", "você", "voce"},
    "fr": {"le", "la", "les", "des", "du", "un", "une", "est", "dans", "pour", "avec", "qui", "que", "sur", "pas"},
    "it": {"il", "lo", "la", "gli", "le", "di", "del", "della", "che", "con", "per", "come", "non", "una", "nel"},
    "de": {"der", "die", "das", "und", "ist", "ein", "eine", "mit", "für", "auf", "wie", "nicht", "von", "zu"},
    "ca": {"els", "les", "amb", "per", "què", "com", "una", "del", "dels", "al", "als", "aquest", "aquesta"},
    "en": {"the", "and", "for", "with", "how", "what", "why", "this", "that", "from", "your", "into", "is"},
}


@dataclass
class LanguageLock:
    detected_lang: str
    target_lingq_lang: str
    confidence: str  # "high" | "medium" | "low"
    reason: str
    fallback_note: str | None = None


def map_yt_lang_to_lingq(yt_lang: str) -> str:
    """Map YouTube languageCode to LingQ language code."""
    if not yt_lang:
        return ""
    if yt_lang in {"yue-Hant", "yue-HK", "yue"}:
        return "hk"
    if yt_lang in {"zh-Hant", "zh-HK", "zh-TW"}:
        return "zh-t"
    if yt_lang in {"zh-Hans", "zh-CN"}:
        return "zh"
    base = yt_lang.split("-")[0].lower()
    if base == "iw":
        return "he"
    if base == "fil":
        return "tl"
    return base


def apply_lingq_fallback(lang: str) -> tuple[str, str | None]:
    """Route non-LingQ languages to their closest LingQ section."""
    if lang in NON_LINGQ_FALLBACK_MAP:
        target, reason = NON_LINGQ_FALLBACK_MAP[lang]
        return target, reason
    return lang, None


def _count_scripts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {
        "kana": 0,
        "hangul": 0,
        "han": 0,
        "cyrillic": 0,
        "hebrew": 0,
        "arabic": 0,
        "greek": 0,
        "ascii_alpha": 0,
    }
    for ch in text:
        o = ord(ch)
        if (0x3040 <= o <= 0x30FF) or (0x31F0 <= o <= 0x31FF):
            counts["kana"] += 1
        elif (0xAC00 <= o <= 0xD7AF) or (0x1100 <= o <= 0x11FF):
            counts["hangul"] += 1
        elif 0x4E00 <= o <= 0x9FFF:
            counts["han"] += 1
        elif 0x0400 <= o <= 0x04FF:
            counts["cyrillic"] += 1
        elif 0x0590 <= o <= 0x05FF:
            counts["hebrew"] += 1
        elif 0x0600 <= o <= 0x06FF:
            counts["arabic"] += 1
        elif 0x0370 <= o <= 0x03FF:
            counts["greek"] += 1
        elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            counts["ascii_alpha"] += 1
    return counts


def detect_title_language(
    title: str,
    channel: str = "",
    default_audio_lang: str | None = None,
) -> LanguageLock | None:
    """Phase A: Pre-fetch native language lock from title script ratios and Latin clues."""
    title_clean = title.strip()
    channel_clean = channel.strip()
    combined = f"{title_clean} {channel_clean}".strip()
    if not combined:
        return None
    if "disventure camp" in combined.lower():
        return LanguageLock(
            detected_lang="pt",
            target_lingq_lang="pt",
            confidence="high",
            reason="title_rule:disventure_camp->pt",
        )

    def _detect_script_lock(text: str, conf: str, src: str) -> LanguageLock | None:
        c = _count_scripts(text)
        non_ascii = c["kana"] + c["hangul"] + c["han"] + c["cyrillic"] + c["hebrew"] + c["arabic"] + c["greek"]
        total_letters = non_ascii + c["ascii_alpha"]
        if total_letters > 0 and (non_ascii / total_letters >= 0.25 or non_ascii >= 3):
            ratio = non_ascii / max(total_letters, 1)
            if c["kana"] > 0:
                lang, label = "ja", "kana"
            elif c["hangul"] > 0:
                lang, label = "ko", "hangul"
            elif c["han"] > 0:
                lang, label = "zh", "cjk_han"
            elif c["cyrillic"] > 0:
                lang = "uk" if re.search(r"[єіїґЄІЇҐ]", text) else "ru"
                label = "cyrillic"
            elif c["hebrew"] > 0:
                lang, label = "he", "hebrew"
            elif c["arabic"] > 0:
                lang, label = "ar", "arabic"
            else:
                lang, label = "el", "greek"
            target, fb = apply_lingq_fallback(lang)
            return LanguageLock(
                detected_lang=lang,
                target_lingq_lang=target,
                confidence=conf,
                reason=f"{label}_ratio={ratio:.2f} ({src})",
                fallback_note=fb,
            )
        return None

    t_counts = _count_scripts(title_clean)
    t_total = sum(t_counts.values())
    if title_clean:
        title_lock = _detect_script_lock(title_clean, "high", "title")
        if title_lock:
            return title_lock
    if t_total == 0 and channel_clean:
        chan_lock = _detect_script_lock(channel_clean, "medium", "channel")
        if chan_lock:
            return chan_lock

    # Latin-script scoring: diacritics + stopwords + defaultAudioLanguage (title first)
    def _score_latin(text: str) -> dict[str, int]:
        sc: dict[str, int] = {k: 0 for k in _STOPWORDS}
        sc.update({"pl": 0, "cs": 0, "ro": 0, "tr": 0, "eu": 0, "gl": 0})
        if re.search(r"[łŁąęźż]", text):
            sc["pl"] += 4
        if re.search(r"[řěůŘĚŮ]", text):
            sc["cs"] += 4
        if re.search(r"[ğışİĞİŞ]", text):
            sc["tr"] += 4
        if re.search(r"[șțȘȚ]", text):
            sc["ro"] += 4
        if "ß" in text:
            sc["de"] += 4
        if re.search(r"[ñÑ¿¡]", text):
            sc["es"] += 3
        if re.search(r"[ãõÃÕ]", text):
            sc["pt"] += 3

        words = set(re.findall(r"[a-zA-ZÀ-ÿ]+", text.lower()))
        for lang, sw in _STOPWORDS.items():
            sc[lang] = sc.get(lang, 0) + len(words & sw)

        if default_audio_lang:
            mapped = map_yt_lang_to_lingq(default_audio_lang)
            if mapped in sc:
                sc[mapped] += 3
        return sc

    scores = _score_latin(title_clean or combined)
    best_lang = max(scores, key=lambda k: scores[k])
    if scores[best_lang] < 2 and channel_clean and title_clean:
        scores = _score_latin(combined)
        best_lang = max(scores, key=lambda k: scores[k])
    if scores[best_lang] >= 2:
        target, fb = apply_lingq_fallback(best_lang)
        return LanguageLock(
            detected_lang=best_lang,
            target_lingq_lang=target,
            confidence="medium",
            reason=f"latin_score={scores[best_lang]} (title/audio)",
            fallback_note=fb,
        )

    if default_audio_lang:
        mapped = map_yt_lang_to_lingq(default_audio_lang)
        target, fb = apply_lingq_fallback(mapped)
        return LanguageLock(
            detected_lang=mapped,
            target_lingq_lang=target,
            confidence="low",
            reason=f"defaultAudioLanguage={default_audio_lang}",
            fallback_note=fb,
        )
    return None
