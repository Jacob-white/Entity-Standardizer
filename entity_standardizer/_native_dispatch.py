"""Dynamic loader and dispatcher for optional Rust PyO3 acceleration (_entity_standardizer_rs)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
from pathlib import Path
import re
from typing import Any

from entity_standardizer.normalization import (
    _TIME_RANGE_RE,
    _fold_latin_diacritics_py,
    _fold_unicode_digits_py,
    _fold_vanity_digits_py,
    decode_vanity_phone,
    extract_extension,
    split_primary_phone,
    strip_invisible_format_chars,
)

_ZERO_TRUNK_CALLING_CODES: frozenset[str] = frozenset(
    {
        "20", "211", "212", "213", "218", "231", "232", "233", "234", "243", "249", "250",
        "251", "252", "254", "255", "256", "260", "261", "262", "263", "264", "265", "27",
        "291", "31", "32", "33", "353", "355", "358", "359", "370", "373", "374", "377",
        "380", "381", "382", "385", "386", "387", "389", "40", "41", "421", "423", "43",
        "44", "46", "49", "500", "508", "51", "53", "54", "55", "57", "58", "590", "591",
        "593", "594", "595", "596", "598", "60", "61", "62", "63", "64", "66", "672", "686",
        "81", "82", "84", "850", "855", "856", "86", "880", "886", "90", "91", "92", "93",
        "94", "95", "961", "962", "963", "964", "966", "967", "970", "971", "972", "976",
        "977", "98", "994", "995", "996",
    }
)


def _env_forces_pure() -> bool:
    """Return True if operator environment variables request pure-Python execution."""
    for key in ("ENTITY_STANDARDIZER_FORCE_PURE", "ADDRESS_STANDARDIZER_FORCE_PURE"):
        if os.environ.get(key, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def _load_native_module(release_dir: Path | None = None) -> Any:
    """Import _entity_standardizer_rs or load it from cargo's target/release directory."""
    if release_dir is None:
        if _env_forces_pure():
            return None
        try:
            import _entity_standardizer_rs as mod  # type: ignore[import-not-found]
        except ImportError:
            release_dir = Path(__file__).resolve().parent.parent / "target" / "release"
        else:
            return mod

    for filename in (
        "lib_entity_standardizer_rs.so",
        "lib_entity_standardizer_rs.dylib",
        "_entity_standardizer_rs.pyd",
    ):
        candidate = release_dir / filename
        if candidate.is_file():
            try:
                loader = importlib.machinery.ExtensionFileLoader(
                    "_entity_standardizer_rs", str(candidate)
                )
                spec = importlib.util.spec_from_loader("_entity_standardizer_rs", loader)
                if spec is not None:  # pragma: no branch
                    mod = importlib.util.module_from_spec(spec)
                    loader.exec_module(mod)
                    return mod
            except Exception:
                continue
    return None


_native_mod = _load_native_module()

_PAREN_ZERO_RE = re.compile(r"\(\s*0\s*\)")
_PLUS_BEFORE_DIGIT_RE = re.compile(r"^[^\d+]*\+")


def is_native_available() -> bool:
    """Return True if the compiled Rust extension _entity_standardizer_rs is importable."""
    return _native_mod is not None


def get_engine_info() -> dict[str, Any]:
    """Return diagnostic metadata about the active standardization engine."""
    return {
        "engine": "rust_pyo3" if is_native_available() else "pure_python",
        "native_available": is_native_available(),
    }


def _try_native_call(fn_name: str, *args: Any) -> tuple[bool, Any]:
    """Invoke a native Rust function if loaded; fall back to pure Python on lone UTF-16 surrogates."""
    mod = _native_mod
    fn = getattr(mod, fn_name, None) if mod is not None else None
    if fn is None:
        return False, None
    try:
        return True, fn(*args)
    except UnicodeEncodeError:
        return False, None


def fold_latin_diacritics_dispatch(text: str) -> str:
    """Fold Latin diacritics and stroked characters using Rust if available, else Python."""
    ok, result = _try_native_call("fold_latin_diacritics_rs", text)
    if ok:
        return str(result)
    return _fold_latin_diacritics_py(text)


def fold_vanity_digits_dispatch(text: str) -> str:
    """Fold uppercase/lowercase ASCII letters to ITU-T E.161 keypad digits using Rust if available."""
    ok, result = _try_native_call("fold_vanity_digits_rs", text)
    if ok:
        return str(result)
    return _fold_vanity_digits_py(text)


def fold_unicode_digits_dispatch(text: str) -> tuple[str, bool]:
    """Fold non-ASCII Unicode numerals and full-width punctuation using Rust if available."""
    ok, result = _try_native_call("fold_unicode_digits_rs", text)
    if ok:
        folded, changed = result
        return str(folded), bool(changed)
    return _fold_unicode_digits_py(text)


def extract_digits_dispatch(text: str) -> str:
    """Extract ASCII digits ('0'..'9') using Rust if available."""
    ok, result = _try_native_call("extract_digits_rs", text)
    if ok:
        return str(result)
    return "".join(ch for ch in text if "0" <= ch <= "9")


def normalize_company_tokens_dispatch(text: str) -> tuple[list[str], bool, bool] | None:
    """Normalize company tokens using Rust if available, returning (tokens, amp_norm, init_col) or None."""
    ok, result = _try_native_call("normalize_company_tokens_rs", text)
    if ok:
        tokens, amp_norm, init_col = result
        return list(tokens), bool(amp_norm), bool(init_col)
    return None


def normalize_batch_company_tokens_dispatch(
    texts: list[str],
) -> list[tuple[list[str], bool, bool]] | None:
    """Batch-normalize company tokens using Rust if available, or return None."""
    ok, result = _try_native_call("normalize_batch_company_tokens_rs", texts)
    if ok:
        return [
            (list(tokens), bool(amp_norm), bool(init_col))
            for tokens, amp_norm, init_col in result
        ]
    return None


def compute_soundex_dispatch(token: str) -> str:
    """Compute American Soundex code using Rust if available."""
    ok, result = _try_native_call("compute_soundex", token)
    if ok:
        return str(result)
    from entity_standardizer.address.phonetics import _pure_compute_soundex

    return _pure_compute_soundex(token)


def _damerau_levenshtein_distance_py(s1: str, s2: str) -> int:
    """Pure-Python true Damerau-Levenshtein edit distance."""
    if s1 == s2:
        return 0
    len1, len2 = len(s1), len(s2)
    if len1 == 0:
        return len2
    if len2 == 0:
        return len1

    inf = len1 + len2
    da: dict[str, int] = {}
    h = [[0] * (len2 + 2) for _ in range(len1 + 2)]

    h[0][0] = inf
    for i in range(len1 + 1):
        h[i + 1][0] = inf
        h[i + 1][1] = i
    for j in range(len2 + 1):
        h[0][j + 1] = inf
        h[1][j + 1] = j

    for i in range(1, len1 + 1):
        db = 0
        for j in range(1, len2 + 1):
            i1 = da.get(s2[j - 1], 0)
            j1 = db
            if s1[i - 1] == s2[j - 1]:
                cost = 0
                db = j
            else:
                cost = 1
            h[i + 1][j + 1] = min(
                h[i][j + 1] + 1,
                h[i + 1][j] + 1,
                h[i][j] + cost,
                h[i1][j1] + (i - i1 - 1) + 1 + (j - j1 - 1),
            )
        da[s1[i - 1]] = i

    return h[len1 + 1][len2 + 1]


def damerau_levenshtein_distance_dispatch(s1: str, s2: str) -> int:
    """Compute Damerau-Levenshtein distance using Rust if available."""
    ok, result = _try_native_call("damerau_levenshtein_distance_rs", s1, s2)
    if ok:
        return int(result)
    return _damerau_levenshtein_distance_py(s1, s2)


_INTEGRAL_FLOAT_PHONE_RE = re.compile(r"^\s*(\+?\d{7,15})\.0+\s*$")


def _strip_integral_float_suffix(raw: str) -> str:
    m = _INTEGRAL_FLOAT_PHONE_RE.match(raw)
    return m.group(1) if m is not None else raw


def standardize_batch_e164_dispatch(
    inputs: list[str],
    default_calling_code: str = "1",
) -> list[str | None]:
    """High-throughput batch E.164 normalization using Rust SIMD/batch core if available."""
    ok, result = _try_native_call("standardize_batch_e164_rs", inputs, default_calling_code)
    if ok:
        return list(result)
    default_cc = default_calling_code.strip()
    if default_cc.startswith("+"):
        default_cc = default_cc[1:]
    if not default_cc or not (default_cc.isascii() and default_cc.isdigit()):
        return [None] * len(inputs)
    results: list[str | None] = []
    for raw in inputs:
        cleaned_raw = _strip_integral_float_suffix(strip_invisible_format_chars(raw))
        folded, _ = _fold_unicode_digits_py(cleaned_raw)
        primary, _ = split_primary_phone(folded)
        no_ext, _ = extract_extension(primary)
        if _TIME_RANGE_RE.search(no_ext):
            results.append(None)
            continue
        decoded, _ = decode_vanity_phone(no_ext)
        cleaned = _PAREN_ZERO_RE.sub("", decoded).strip()
        has_plus = bool(_PLUS_BEFORE_DIGIT_RE.match(cleaned))
        digits = "".join(ch for ch in cleaned if "0" <= ch <= "9")
        if len(digits) < 7 or len(digits) > 15:
            results.append(None)
            continue
        if has_plus:
            results.append(f"+{digits}")
            continue
        if default_cc == "1":
            if len(digits) == 10:
                results.append(f"+1{digits}")
                continue
            if len(digits) == 11 and digits.startswith("1"):
                results.append(f"+{digits}")
                continue
            if (
                len(digits) == 11
                and cleaned.isascii()
                and cleaned.isdigit()
                and digits.startswith(
                    (
                        "01",
                        "020",
                        "023",
                        "024",
                        "028",
                        "029",
                        "071",
                        "072",
                        "073",
                        "074",
                        "075",
                        "077",
                        "078",
                        "079",
                    )
                )
            ):
                results.append(f"+44{digits[1:]}")
                continue
            results.append(None)
            continue
        elif digits.startswith("0") and len(digits) >= 8 and default_cc in _ZERO_TRUNK_CALLING_CODES:
            digits = digits[1:]
        combined = f"{default_cc}{digits}"
        results.append(f"+{combined}" if len(combined) <= 15 else None)
    return results


def _resolve_batch_calling_code(
    country_or_cc: str,
    default_calling_code: str = "1",
) -> str | None:
    from entity_standardizer.registry import CountryDialRegistry, get_dial_plan

    tok = country_or_cc.strip()
    if not tok:
        cc_default = default_calling_code.strip().lstrip("+")
        return cc_default if cc_default in CountryDialRegistry._BY_CALLING_CODE else None
    stripped_plus = tok[1:] if tok.startswith("+") else tok
    if stripped_plus.isascii() and stripped_plus.isdigit():
        return stripped_plus if stripped_plus in CountryDialRegistry._BY_CALLING_CODE else None
    plan = get_dial_plan(tok)
    return plan.calling_code if plan is not None else None


def standardize_batch_with_country_dispatch(
    pairs: list[tuple[str, str]],
) -> list[str | None]:
    """High-throughput heterogeneous country batch E.164 normalization using Rust if available."""
    if _native_mod is not None and getattr(_native_mod, "standardize_batch_with_country_rs", None) is not None:
        cc_cache: dict[str, str] = {}
        resolved_countries: list[str] = []
        for _, country_or_cc in pairs:
            cached_cc = cc_cache.get(country_or_cc)
            if cached_cc is None:
                resolved = _resolve_batch_calling_code(country_or_cc, "1")
                cached_cc = resolved if resolved is not None else "__INVALID__"
                cc_cache[country_or_cc] = cached_cc
            resolved_countries.append(cached_cc)
        ok, result = _try_native_call(
            "standardize_batch_with_country_rs",
            [raw for raw, _ in pairs],
            resolved_countries,
            "1",
        )
        if ok:
            return list(result)
    out: list[str | None] = []
    for raw, country_or_cc in pairs:
        cc = _resolve_batch_calling_code(country_or_cc, "1")
        if cc is None:
            out.append(None)
        else:
            out.append(standardize_batch_e164_dispatch([raw], cc)[0])
    return out
