"""Lexical normalization, Unicode numeral folding, extension extraction, and ITU-T E.161 vanity decoding."""

from __future__ import annotations

import html
import html.entities
import re
import unicodedata

# Multi-script Unicode numeral & telephony punctuation translation table
_UNICODE_TRANSLATION_MAP: dict[int, str] = {
    # Full-width ASCII digits and telephony punctuation
    ord("０"): "0", ord("１"): "1", ord("２"): "2", ord("３"): "3", ord("４"): "4",
    ord("５"): "5", ord("６"): "6", ord("７"): "7", ord("８"): "8", ord("９"): "9",
    ord("＋"): "+", ord("－"): "-", ord("（"): "(", ord("）"): ")",
    ord("–"): "-", ord("—"): "-", ord("−"): "-", ord("‑"): "-",
    # Arabic-Indic digits (U+0660..U+0669)
    0x0660: "0", 0x0661: "1", 0x0662: "2", 0x0663: "3", 0x0664: "4",
    0x0665: "5", 0x0666: "6", 0x0667: "7", 0x0668: "8", 0x0669: "9",
    # Eastern Arabic-Indic / Persian digits (U+06F0..U+06F9)
    0x06F0: "0", 0x06F1: "1", 0x06F2: "2", 0x06F3: "3", 0x06F4: "4",
    0x06F5: "5", 0x06F6: "6", 0x06F7: "7", 0x06F8: "8", 0x06F9: "9",
    # Devanagari digits (U+0966..U+096F)
    0x0966: "0", 0x0967: "1", 0x0968: "2", 0x0969: "3", 0x096A: "4",
    0x096B: "5", 0x096C: "6", 0x096D: "7", 0x096E: "8", 0x096F: "9",
}

# ITU-T E.161 standard telephone keypad mapping
ITU_E161_KEYPAD_MAP: dict[str, str] = {
    "A": "2", "B": "2", "C": "2",
    "D": "3", "E": "3", "F": "3",
    "G": "4", "H": "4", "I": "4",
    "J": "5", "K": "5", "L": "5",
    "M": "6", "N": "6", "O": "6",
    "P": "7", "Q": "7", "R": "7", "S": "7",
    "T": "8", "U": "8", "V": "8",
    "W": "9", "X": "9", "Y": "9", "Z": "9",
}

_INVISIBLE_CF_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]")


def strip_invisible_format_chars(text: str) -> str:
    """Remove zero-width and invisible Unicode format characters before lexical parsing."""
    return _INVISIBLE_CF_RE.sub("", text)


# Extension patterns at the end of a phone string (RFC 3966 ;ext=/;isub=, parenthesized, separators, DTMF)
_EXTENSION_RE = re.compile(
    r"(?:"
    r";\s*(?:ext|isub)=([0-9]{1,10})"
    r"|\(\s*(?:ext\.?|extension|xt\.?|int\.?|interno|ramal|poste|dw|durchwahl|доб\.?|内線|x\.?|#)\s*[:\-=#]?\s*([0-9]{1,10})\s*\)"
    r"|(?:[/|,;\s]+)(?:"
    r"(?:ext\.?|extension|xt\.?|int\.?|interno|ramal|poste|dw|durchwahl|доб\.?|内線)\s*[:\-=#]?\s*"
    r"|x\.?\s*[:\-=#]?\s*"
    r"|#\s*"
    r")([0-9]{1,10})"
    r"|(?<=\d)\s*(?:(?:ext\.?|xt\.?|x\.?|#)\s*[:\-=#]?\s*([0-9]{1,10})|(?:[,;#]+|[pw]+)\s*([0-9]{1,10}))"
    r")\s*$",
    re.IGNORECASE,
)

# Leading label or RFC 3966 URI prefix (supports arbitrary "Label #N: " prefixes and numbered label separators)
_LEADING_LABEL_RE = re.compile(
    r"^\s*(?:tel:|(?:[A-Za-z][A-Za-z0-9\s./&_'\-#]{0,25}:\s*|"
    r"(?:primary|main|work|cell|mobile|mob|office|desk|line|phone|call|contact|whatsapp|direct|home|tel|ph|fax)\.?(?:\s+#\d{1,2}(?:\s*[:\-]\s*|\s+)|\s+\d{1,2}\s+-\s+|\s*[:\-]\s*|\s+))+)",
    re.IGNORECASE,
)

_TRAILING_NOTE_RE = re.compile(r"\([A-Za-z\s.,'\-]{2,}\)\s*$")
_TRAILING_NOTE_INNER_RE = re.compile(r"\([A-Za-z\s.,'\-]{2,}\)")
_TRAILING_AVAIL_NOTE_RE = re.compile(
    r"(?:[\s,;/(]+)(?:24\s*(?:hrs?|hours?)|24/7)\)?\s*$",
    re.IGNORECASE,
)
_TRAILING_PHONE_LABELS: frozenset[str] = frozenset(
    {
        "OFFICE",
        "WORK",
        "HOME",
        "CELL",
        "MOBILE",
        "MOB",
        "MAIN",
        "DIRECT",
        "FAX",
        "LINE",
        "DESK",
        "PRIMARY",
        "SECONDARY",
        "PERSONAL",
        "EMERGENCY",
        "WHATSAPP",
        "CALL",
        "TEXT",
        "SMS",
    }
)
_TRAILING_LABEL_WORD_RE = re.compile(
    r"\s+(?:office|work|home|cell|mobile|mob|main|direct|fax|line|desk|primary|secondary|personal|whatsapp)\s*$",
    re.IGNORECASE,
)


def _strip_trailing_note(text: str) -> str:
    s = _TRAILING_AVAIL_NOTE_RE.sub("", text).rstrip()
    if not s.endswith(")"):
        return s
    lp = s.rfind("(")
    if lp != -1 and _TRAILING_NOTE_INNER_RE.fullmatch(s[lp:]):
        return s[:lp].rstrip()
    return s


def _match_extension(cleaned: str) -> tuple[int, str, str] | None:
    if not cleaned or not (cleaned[-1].isdigit() or cleaned[-1] == ")"):
        return None
    offset = max(0, len(cleaned) - 65)
    match = _EXTENSION_RE.search(cleaned, pos=offset)
    if not match:
        return None
    ext = next(g for g in match.groups() if g is not None)
    return match.start(), match.group(0).rstrip(), ext


# Vanity token pattern: digits/prefix followed by separator and 3-11 alphanumeric vanity letters/digits
_VANITY_CANDIDATE_RE = re.compile(
    r"(\+?[0-9()\s.,\-]{3,16}[-\s.,]?)(?=[A-Za-z]|401[Kk]\b)"
    r"([A-Za-z0-9]*(?:[A-Za-z]{3,8}|[A-Za-z]{1,2}[-\s][A-Za-z]{2,8}|401[Kk])[A-Za-z0-9]*(?:[-\s][A-Za-z0-9]{2,6})?)"
)

_TIME_RANGE_RE = re.compile(r"\b\d{1,2}:\d{2}\s*(?:AM|PM)\b", re.IGNORECASE)
_MULTI_PHONE_SEMI_SLASH_RE = re.compile(
    r"(?:;|/(?!(?<=\b24/)7\b)|\||&)(?!\s*(?:(?:ext\.?|extension|xt\.?|int\.?|interno|ramal|poste|dw|durchwahl|доб\.?|内線|x\.?|isub)(?:\b|[:\-=#.\s]{0,8}\d)|#))",
    re.IGNORECASE,
)
_SPACE_DOUBLE_NANP_RE = re.compile(
    r"^\s*(\(?[2-9]\d{2}\)?[\s.\-]?\d{3}[\s.\-]?\d{4})\s+(\(?[2-9]\d{2}\)?[\s.\-]?\d{3}[\s.\-]?\d{4})\s*$"
)
_HYPHEN_MULTI_NANP_RE = re.compile(
    r"^\s*([2-9]\d{2}-[2-9]\d{2}-\d{4})-(?:\d{3}-\d{3}-\d{3,4}|\d{7,10})\s*$"
)
_HYPHEN_NANP_EXT_RE = re.compile(
    r"^\s*([2-9]\d{2}-[2-9]\d{2}-\d{4})(?:-(\d{1,5})|(\d{3,5}))\s*$"
)


def _fold_unicode_digits_py(text: str) -> tuple[str, bool]:
    """Pure-Python implementation of multi-script Unicode numeral folding."""
    folded = text.translate(_UNICODE_TRANSLATION_MAP)
    return folded, (folded != text)


_E161_ASCII_TRANSLATION_TABLE: dict[int, str] = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "2223334445556667777888999922233344455566677778889999",
)


def _fold_vanity_digits_py(text: str) -> str:
    """Pure-Python implementation of ITU-T E.161 keypad character folding."""
    return text.translate(_E161_ASCII_TRANSLATION_TABLE)


from entity_standardizer import _native_dispatch  # noqa: E402

_TRAILING_PUNCT_RE = re.compile(r"[!?|,;\s]+$")
_TRAILING_PUNCT_DASH_RE = re.compile(r"[!?|,;\-\s]+$")
_ALIAS_SEP_RE = re.compile(r"[\s,]+")


def fold_unicode_digits(text: str) -> tuple[str, bool]:
    """Fold non-ASCII Unicode numerals and full-width punctuation to ASCII equivalents."""
    return _native_dispatch.fold_unicode_digits_dispatch(text)


def strip_leading_label(text: str) -> str:
    """Strip leading URI schemes ('tel:') and arbitrary conversational labels ('Contact: ', 'WhatsApp: ')."""
    return _LEADING_LABEL_RE.sub("", text).strip()


def _is_clean_nanp_segment(seg: str) -> bool:
    """Return True if a multi-phone segment represents a clean 10- or 11-digit NANP candidate."""
    cleaned = _strip_trailing_note(seg).strip()
    cleaned = _TRAILING_PUNCT_RE.sub("", cleaned)
    ext_m = _match_extension(cleaned)
    if ext_m is not None:
        cleaned = cleaned[: ext_m[0]].strip()
    pure_digits = "".join(c for c in cleaned if c.isdigit())
    if len(pure_digits) < 10 and len(pure_digits) >= 3 and _VANITY_CANDIDATE_RE.search(cleaned):
        digits = "".join(c for c in _fold_vanity_digits_py(cleaned) if c.isdigit())
    elif any(ch.isalpha() for ch in cleaned):
        return False
    else:
        digits = pure_digits
    if len(digits) == 10 and digits[0] in "23456789" and digits[3] in "23456789":
        return True
    return len(digits) == 11 and digits[0] == "1" and digits[1] in "23456789" and digits[4] in "23456789"


def split_primary_phone(text: str) -> tuple[str, bool]:
    """If text contains multiple complete phone numbers separated by ';', '/', '|', '&', ',', or whitespace, return (primary_phone, was_split)."""
    parts = _MULTI_PHONE_SEMI_SLASH_RE.split(text)
    if (
        len(parts) >= 2
        and sum(c.isdigit() for c in parts[0]) >= 7
        and (
            sum(c.isdigit() for c in parts[1]) >= 7
            or (
                "/" in text
                and ";" not in text
                and sum(c.isdigit() for c in parts[0]) >= 9
                and 1 <= sum(c.isdigit() for c in parts[1]) <= 6
                and not any(c.isalpha() for c in parts[1])
            )
        )
    ):
        p0, _ = split_primary_phone(parts[0])
        return p0.strip(), True

    if "," in text:
        cparts = text.split(",")
        for i in range(1, len(cparts)):
            p0 = ",".join(cparts[:i]).strip()
            p1 = cparts[i].strip()
            d0 = sum(c.isdigit() for c in p0)
            a0 = sum(c.isalpha() for c in p0)
            d1 = sum(c.isdigit() for c in p1)
            if (d0 >= 7 or (d0 >= 3 and d0 + a0 >= 7 and a0 >= 3)) and d1 >= 7:
                p0_sub, _ = split_primary_phone(p0)
                if not _is_clean_nanp_segment(p0_sub):
                    for alt_raw in cparts[i:]:
                        alt_sub, _ = split_primary_phone(alt_raw.strip())
                        if _is_clean_nanp_segment(alt_sub):
                            return alt_sub.strip(), True
                return p0_sub.strip(), True

    m_space = _SPACE_DOUBLE_NANP_RE.match(text)
    if m_space:
        return m_space.group(1).strip(), True

    m_hyph_multi = _HYPHEN_MULTI_NANP_RE.match(text)
    if m_hyph_multi:
        return m_hyph_multi.group(1).strip(), True

    return text, False


def extract_extension(text: str) -> tuple[str, str | None]:
    """Extract a trailing numeric extension and return (base_text, extension)."""
    primary, _ = split_primary_phone(text)
    # Strip trailing non-digit comments first if they follow an extension or base number
    cleaned = _strip_trailing_note(primary).strip()
    cleaned = _TRAILING_PUNCT_RE.sub("", cleaned)
    if sum(c.isdigit() for c in cleaned) >= 7:
        cleaned = _TRAILING_LABEL_WORD_RE.sub("", cleaned).strip()
    ext_m = _match_extension(cleaned)
    if ext_m is not None:
        start_idx, full_match, ext = ext_m
        base = cleaned[:start_idx].strip()
        delim = full_match[: len(full_match) - len(ext)].strip()
        if "," in delim and not any(ch.isalpha() for ch in delim):
            base_digits = sum(c.isdigit() for c in base)
            if base_digits < 10 or "," in base:
                return cleaned, None
        base = _TRAILING_PUNCT_DASH_RE.sub("", base)
        return base, ext
    m_hyph_ext = _HYPHEN_NANP_EXT_RE.match(cleaned)
    if m_hyph_ext:
        return m_hyph_ext.group(1), (m_hyph_ext.group(2) or m_hyph_ext.group(3))
    return cleaned, None


def decode_vanity_phone(text: str) -> tuple[str, str | None]:
    """Detect and decode ITU-T E.161 alphanumeric vanity phone numbers (e.g., 1-800-FLOWERS)."""
    if _TIME_RANGE_RE.search(text):
        return text.strip(), None

    stripped = strip_leading_label(text)
    match = _VANITY_CANDIDATE_RE.search(stripped)
    if not match:
        return stripped, None

    # Guard against trailing conversational/label words after a complete local (7-9 digit) or 10+ digit phone number
    digits_before_alpha = sum(ch.isdigit() for ch in stripped[:match.start(2)])
    prefix_part = match.group(1)
    alpha_part = match.group(2)
    alpha_alnum = sum(ch.isalnum() for ch in alpha_part)
    if digits_before_alpha >= 10 or (
        digits_before_alpha >= 7
        and (
            digits_before_alpha + alpha_alnum > 11
            or alpha_part.strip().upper() in _TRAILING_PHONE_LABELS
        )
    ):
        return stripped[:match.start(2)].strip(), None

    # Reconstruct clean vanity alias
    raw_alias = (prefix_part + alpha_part).strip().upper()
    raw_alias = _ALIAS_SEP_RE.sub("-", raw_alias)

    decoded_tail = _native_dispatch.fold_vanity_digits_dispatch(alpha_part.upper())
    replaced = stripped[:match.start()] + prefix_part + decoded_tail + stripped[match.end():]
    return replaced, raw_alias


LATIN_LIGATURE_AND_STROKE_MAP: dict[str, str] = {
    "ø": "o",
    "Ø": "O",
    "ł": "l",
    "Ł": "L",
    "đ": "d",
    "Đ": "D",
    "ħ": "h",
    "Ħ": "H",
    "ß": "ss",
    "ẞ": "SS",
    "æ": "ae",
    "Æ": "AE",
    "œ": "oe",
    "Œ": "OE",
    "ð": "d",
    "Ð": "D",
    "þ": "th",
    "Þ": "TH",
}

_DIACRITIC_STROKE_MAP = str.maketrans(LATIN_LIGATURE_AND_STROKE_MAP)


def _build_latin_diacritics_translate_table() -> dict[int, str | None]:
    """Build a comprehensive translation table matching Rust's fold_latin_diacritics_to_chars.

    Maps 854 codepoints:
    - 320 combining diacritical marks in Latin blocks to None (deleted)
    - 30 Latin ligatures and digraphs to multi-character expansions
    - 504 Latin precomposed diacritics and stroked letters to ASCII base characters
    Non-Latin scripts (Cyrillic, Greek, Arabic, Hangul, CJK, Devanagari, Thai) and
    symbols are untouched.
    """
    mapping: dict[int, str | None] = {}

    # 1. Drop combining diacritical marks in Latin combining blocks
    combining_ranges = (
        (0x0300, 0x036F),  # Combining Diacritical Marks
        (0x1AB0, 0x1AFF),  # Combining Diacritical Marks Extended
        (0x1DC0, 0x1DFF),  # Combining Diacritical Marks Supplement
        (0x20D0, 0x20FF),  # Combining Diacritical Marks for Symbols
        (0xFE20, 0xFE2F),  # Combining Half Marks
    )
    for start, end in combining_ranges:
        for cp in range(start, end + 1):
            mapping[cp] = None

    # 2. Multi-character Latin ligatures and digraphs
    multi_char_expansions = {
        "ß": "ss",
        "ẞ": "SS",
        "æ": "ae",
        "ǣ": "ae",
        "ǽ": "ae",
        "Æ": "AE",
        "Ǣ": "AE",
        "Ǽ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "þ": "th",
        "Þ": "TH",
        "Ǆ": "DZ",
        "Ǳ": "DZ",
        "ǅ": "Dz",
        "ǲ": "Dz",
        "ǆ": "dz",
        "ǳ": "dz",
        "Ĳ": "IJ",
        "ĳ": "ij",
        "Ǉ": "LJ",
        "ǈ": "Lj",
        "ǉ": "lj",
        "Ǌ": "NJ",
        "ǋ": "Nj",
        "ǌ": "nj",
        "Ŀ": "L\u00b7",
        "ŀ": "l\u00b7",
        "ẚ": "a\u02be",
        "ŉ": "\u02bcn",
    }
    for ch, repl in multi_char_expansions.items():
        mapping[ord(ch)] = repl

    # 3. Stroked letters and single-char overrides
    single_char_overrides = {
        "đ": "d",
        "Đ": "D",
        "ð": "d",
        "Ð": "D",
        "ħ": "h",
        "Ħ": "H",
        "ł": "l",
        "Ł": "L",
        "ø": "o",
        "Ø": "O",
        "ǿ": "o",
        "Ǿ": "O",
        "ſ": "s",
        "ẛ": "s",
        "Ǯ": "Ʒ",
        "ǯ": "ʒ",
    }
    for ch, repl in single_char_overrides.items():
        mapping[ord(ch)] = repl

    # 4. Decompose Latin characters in standard Latin blocks:
    # Latin-1 Supplement (0x00C0..0x00FF), Latin Extended-A (0x0100..0x017F),
    # Latin Extended-B (0x0180..0x024F), Latin Extended Additional (0x1E00..0x1EFF)
    latin_blocks = (
        (0x00C0, 0x00FF),
        (0x0100, 0x017F),
        (0x0180, 0x024F),
        (0x1E00, 0x1EFF),
    )
    for start, end in latin_blocks:
        for cp in range(start, end + 1):
            if cp in mapping:
                continue
            ch = chr(cp)
            nfd = unicodedata.normalize("NFD", ch)
            if len(nfd) > 1 and unicodedata.combining(nfd[1]):
                mapping[cp] = nfd[0]

    return mapping


_LATIN_DIACRITICS_TRANSLATE_TABLE: dict[int, str | None] = _build_latin_diacritics_translate_table()


def _fold_latin_diacritics_py(text: str) -> str:
    """Pure-Python implementation of Latin diacritic and stroke folding."""
    if text.isascii():
        return text
    return text.translate(_LATIN_DIACRITICS_TRANSLATE_TABLE)


def fold_latin_diacritics(text: str) -> str:
    """Fold Latin diacritics and stroked characters (ø, ł, đ, ħ) to ASCII letters."""
    return _native_dispatch.fold_latin_diacritics_dispatch(text)


_STRICT_HTML_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|([A-Za-z][A-Za-z0-9]+));")


def _replace_strict_html_entity(match: re.Match[str]) -> str:
    named = match.group(1)
    if named is not None:
        return html.entities.html5.get(f"{named};", match.group(0))
    return html.unescape(match.group(0))


def unescape_html_entities(text: str) -> tuple[str, bool]:
    """Decode semicolon-terminated HTML character references without corrupting bare ampersand prefixes."""
    if "&" not in text or ";" not in text:
        return text, False
    decoded = _STRICT_HTML_ENTITY_RE.sub(_replace_strict_html_entity, text)
    return decoded, (decoded != text)
