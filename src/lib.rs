use pyo3::prelude::*;
use pyo3::types::PyDict;

const VERSION: &str = env!("CARGO_PKG_VERSION");

/// Map an ASCII letter (A-Z, a-z) to its ITU-T E.161 telephone keypad digit.
#[inline]
fn e161_char(ch: char) -> char {
    match ch.to_ascii_uppercase() {
        'A' | 'B' | 'C' => '2',
        'D' | 'E' | 'F' => '3',
        'G' | 'H' | 'I' => '4',
        'J' | 'K' | 'L' => '5',
        'M' | 'N' | 'O' => '6',
        'P' | 'Q' | 'R' | 'S' => '7',
        'T' | 'U' | 'V' => '8',
        'W' | 'X' | 'Y' | 'Z' => '9',
        _ => ch,
    }
}

/// Fold a single Unicode numeral or full-width telephony punctuation character to ASCII.
#[inline]
fn fold_unicode_char(ch: char) -> char {
    let code = ch as u32;
    // Full-width digits '０'..'９' (0xFF10..=0xFF19)
    if (0xFF10..=0xFF19).contains(&code) {
        return char::from_u32(b'0' as u32 + (code - 0xFF10)).unwrap_or(ch);
    }
    // Arabic-Indic digits (0x0660..=0x0669)
    if (0x0660..=0x0669).contains(&code) {
        return char::from_u32(b'0' as u32 + (code - 0x0660)).unwrap_or(ch);
    }
    // Eastern Arabic-Indic digits (0x06F0..=0x06F9)
    if (0x06F0..=0x06F9).contains(&code) {
        return char::from_u32(b'0' as u32 + (code - 0x06F0)).unwrap_or(ch);
    }
    // Devanagari digits (0x0966..=0x096F)
    if (0x0966..=0x096F).contains(&code) {
        return char::from_u32(b'0' as u32 + (code - 0x0966)).unwrap_or(ch);
    }
    match ch {
        '＋' => '+',
        '－' | '–' | '—' | '−' | '‑' => '-',
        '（' => '(',
        '）' => ')',
        _ => ch,
    }
}

/// Fold ASCII letters in a string to ITU-T E.161 digits.
#[pyfunction]
pub fn fold_vanity_digits_rs(input: &str) -> String {
    input.chars().map(e161_char).collect()
}

/// Fold non-ASCII Unicode numerals and full-width punctuation to ASCII, returning (folded, changed).
#[pyfunction]
pub fn fold_unicode_digits_rs(input: &str) -> (String, bool) {
    let mut out = String::with_capacity(input.len());
    let mut changed = false;
    for ch in input.chars() {
        let mapped = fold_unicode_char(ch);
        if mapped != ch {
            changed = true;
        }
        out.push(mapped);
    }
    (out, changed)
}

/// Extract ASCII digits ('0'..'9') from an input string in a single pass.
#[pyfunction]
pub fn extract_digits_rs(input: &str) -> String {
    input.chars().filter(|c| c.is_ascii_digit()).collect()
}

/// Compute Damerau-Levenshtein distance between two strings.
#[pyfunction]
pub fn damerau_levenshtein_distance_rs(s1: &str, s2: &str) -> usize {
    damerau_levenshtein(s1, s2)
}

/// Match Python str.split() / \s whitespace including ASCII file/group/record/unit separators.
#[inline]
fn is_py_ws(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\x1c'..='\x1f')
}

/// Lowercase ASCII A-Z and Cyrillic Д/О/Б while preserving UTF-8 byte offsets 1:1.
fn to_ext_lower_preserving_bytes(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            'A'..='Z' => out.push(ch.to_ascii_lowercase()),
            'Д' => out.push('д'),
            'О' => out.push('о'),
            'Б' => out.push('б'),
            _ => out.push(ch),
        }
    }
    out
}

/// Remove "(0)" with any Python whitespace inside the parentheses.
fn strip_paren_zero_rs(input: &str) -> String {
    let chars: Vec<char> = input.chars().collect();
    let n = chars.len();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    while i < n {
        if chars[i] == '(' {
            let mut j = i + 1;
            while j < n && is_py_ws(chars[j]) {
                j += 1;
            }
            if j < n && chars[j] == '0' {
                let mut k = j + 1;
                while k < n && is_py_ws(chars[k]) {
                    k += 1;
                }
                if k < n && chars[k] == ')' {
                    i = k + 1;
                    continue;
                }
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

/// Strip an optional integral float suffix (e.g. "4155552671.0") before punctuation stripping.
fn strip_integral_float_suffix_rs(input: &str) -> &str {
    let trimmed = input.trim_matches(is_py_ws);
    let Some(dot_idx) = trimmed.rfind('.') else {
        return input;
    };
    let after_dot = &trimmed[dot_idx + 1..];
    if after_dot.is_empty() || !after_dot.bytes().all(|b| b == b'0') {
        return input;
    }
    let before_dot = &trimmed[..dot_idx];
    let digits_part = before_dot.strip_prefix('+').unwrap_or(before_dot);
    if (7..=15).contains(&digits_part.len()) && digits_part.bytes().all(|b| b.is_ascii_digit()) {
        return before_dot;
    }
    input
}

/// Return True if input contains a clock time expression like "8:00AM" or "6:00 PM".
fn is_time_range_rs(input: &str) -> bool {
    let bytes = input.as_bytes();
    for (idx, &b) in bytes.iter().enumerate() {
        if b == b':' && idx >= 1 && idx + 2 < bytes.len() {
            if !bytes[idx - 1].is_ascii_digit() {
                continue;
            }
            let mut hr_start = idx - 1;
            while hr_start > 0 && bytes[hr_start - 1].is_ascii_digit() {
                hr_start -= 1;
            }
            let hr_len = idx - hr_start;
            if hr_len > 2 {
                continue;
            }
            if hr_start > 0 {
                if let Some(prev) = input[..hr_start].chars().next_back() {
                    if prev.is_alphanumeric() || prev == '_' {
                        continue;
                    }
                }
            }
            if !bytes[idx + 1].is_ascii_digit() || !bytes[idx + 2].is_ascii_digit() {
                continue;
            }
            let after_min = input[idx + 3..].trim_start_matches(is_py_ws);
            let lower = after_min.to_ascii_lowercase();
            if lower.starts_with("am") || lower.starts_with("pm") {
                let next_ch = lower.chars().nth(2);
                if next_ch.is_none_or(|c| !c.is_ascii_alphanumeric() && c != '_') {
                    return true;
                }
            }
        }
    }
    false
}

fn strip_invisible_format_chars_rs(input: &str) -> String {
    input
        .chars()
        .filter(|&c| {
            !matches!(
                c,
                '\u{200b}'..='\u{200f}'
                    | '\u{202a}'..='\u{202e}'
                    | '\u{2060}'..='\u{206f}'
                    | '\u{feff}'
                    | '\u{00ad}'
            )
        })
        .collect()
}

fn uses_zero_trunk_rs(cc: &str) -> bool {
    matches!(
        cc,
        "20" | "211" | "212" | "213" | "218" | "231" | "232" | "233" | "234" | "243" | "249"
            | "250" | "251" | "252" | "254" | "255" | "256" | "260" | "261" | "262" | "263"
            | "264" | "265" | "27" | "291" | "31" | "32" | "33" | "353" | "355" | "358"
            | "359" | "370" | "373" | "374" | "377" | "380" | "381" | "382" | "385" | "386"
            | "387" | "389" | "40" | "41" | "421" | "423" | "43" | "44" | "46" | "49"
            | "500" | "508" | "51" | "53" | "54" | "55" | "57" | "58" | "590" | "591"
            | "593" | "594" | "595" | "596" | "598" | "60" | "61" | "62" | "63" | "64"
            | "66" | "672" | "686" | "81" | "82" | "84" | "850" | "855" | "856" | "86"
            | "880" | "886" | "90" | "91" | "92" | "93" | "94" | "95" | "961" | "962"
            | "963" | "964" | "966" | "967" | "970" | "971" | "972" | "976" | "977" | "98"
            | "994" | "995" | "996"
    )
}

fn is_trailing_label_word_rs(word: &str) -> bool {
    matches!(
        word.to_ascii_lowercase().as_str(),
        "office"
            | "work"
            | "home"
            | "cell"
            | "mobile"
            | "mob"
            | "main"
            | "direct"
            | "fax"
            | "line"
            | "desk"
            | "primary"
            | "secondary"
            | "personal"
            | "whatsapp"
    )
}

fn is_trailing_phone_label_rs(word: &str) -> bool {
    is_trailing_label_word_rs(word)
        || matches!(
            word.to_ascii_lowercase().as_str(),
            "emergency" | "call" | "text" | "sms"
        )
}

fn strip_avail_note_rs(input: &str) -> &str {
    let trimmed = input.trim_end_matches(is_py_ws);
    let s = trimmed
        .strip_suffix(')')
        .map(|x| x.trim_end_matches(is_py_ws))
        .unwrap_or(trimmed);
    let lower = s.to_ascii_lowercase();
    let tail_len = if lower.ends_with("24/7") {
        4
    } else if lower.ends_with("hours") && lower[..lower.len() - 5].trim_end_matches(is_py_ws).ends_with("24") {
        lower.len() - lower[..lower.len() - 5].trim_end_matches(is_py_ws).len() + 2
    } else if lower.ends_with("hour") && lower[..lower.len() - 4].trim_end_matches(is_py_ws).ends_with("24") {
        lower.len() - lower[..lower.len() - 4].trim_end_matches(is_py_ws).len() + 2
    } else if lower.ends_with("hrs") && lower[..lower.len() - 3].trim_end_matches(is_py_ws).ends_with("24") {
        lower.len() - lower[..lower.len() - 3].trim_end_matches(is_py_ws).len() + 2
    } else if lower.ends_with("hr") && lower[..lower.len() - 2].trim_end_matches(is_py_ws).ends_with("24") {
        lower.len() - lower[..lower.len() - 2].trim_end_matches(is_py_ws).len() + 2
    } else {
        return trimmed;
    };
    let prefix = &s[..s.len() - tail_len];
    if prefix.ends_with(|c: char| is_py_ws(c) || matches!(c, ',' | ';' | '/' | '(')) {
        return prefix.trim_end_matches(|c: char| is_py_ws(c) || matches!(c, ',' | ';' | '/' | '('));
    }
    trimmed
}

fn strip_trailing_note_rs(input: &str) -> &str {
    let mut s = strip_avail_note_rs(input).trim_end_matches(is_py_ws);
    if s.ends_with(')') {
        if let Some(lp) = s.rfind('(') {
            let inner = &s[lp + 1..s.len() - 1];
            if inner.len() >= 2
                && inner
                    .chars()
                    .all(|c| c.is_ascii_alphabetic() || is_py_ws(c) || matches!(c, '.' | ',' | '\'' | '-'))
            {
                s = s[..lp].trim_end_matches(is_py_ws);
            }
        }
    }
    s = s.trim_end_matches(|c: char| is_py_ws(c) || matches!(c, '!' | '?' | '|' | ',' | ';'));
    if s.chars().filter(|c| c.is_ascii_digit()).count() >= 7 {
        if let Some((ws_idx, ws_ch)) = s.rmatch_indices(is_py_ws).next() {
            let tail_word = s[ws_idx + ws_ch.len()..].trim_matches(is_py_ws);
            if is_trailing_label_word_rs(tail_word) {
                return s[..ws_idx].trim_end_matches(is_py_ws);
            }
        }
    }
    s
}

fn is_ext_keyword_token_rs(tok: &str) -> bool {
    matches!(
        tok,
        "extension"
            | "ext."
            | "ext"
            | "xt."
            | "xt"
            | "int."
            | "int"
            | "interno"
            | "ramal"
            | "poste"
            | "durchwahl"
            | "dw"
            | "доб."
            | "доб"
            | "内線"
            | "x."
            | "x"
    )
}

/// Strip a trailing extension from a single already-split phone segment.
fn strip_extension_single_rs(primary: &str) -> &str {
    let trimmed = strip_trailing_note_rs(primary);
    let lower = to_ext_lower_preserving_bytes(trimmed);

    // 1. Parenthesized extension: "(ext. 104)", "(x104)", "(poste 42)"
    if trimmed.ends_with(')') {
        if let Some(lp) = trimmed.rfind('(') {
            let inner_lower = lower[lp + 1..lower.len() - 1].trim_matches(is_py_ws);
            let tail_digits: String = inner_lower
                .chars()
                .rev()
                .take_while(|c| c.is_ascii_digit())
                .collect();
            if (1..=10).contains(&tail_digits.len()) {
                let kw_raw = inner_lower[..inner_lower.len() - tail_digits.len()]
                    .trim_end_matches(|c: char| is_py_ws(c) || matches!(c, ':' | '-' | '=' | '#'));
                if kw_raw == "#" || is_ext_keyword_token_rs(kw_raw) {
                    return trimmed[..lp]
                        .trim_end_matches(|c: char| {
                            is_py_ws(c) || matches!(c, '!' | '?' | ',' | ';' | '|' | '/' | '-')
                        })
                        .trim_matches(is_py_ws);
                }
            }
        }
    }

    // 2. Numeric extension anchored at end of string
    let digit_end = trimmed.len();
    let digit_start = trimmed
        .char_indices()
        .rev()
        .take_while(|(_, c)| c.is_ascii_digit())
        .map(|(i, _)| i)
        .last()
        .unwrap_or(digit_end);
    let ext_len = digit_end - digit_start;
    if (1..=10).contains(&ext_len) {
        let before_digits = &lower[..digit_start];
        // Direct ";ext=" or ";isub="
        for rfc in [";ext=", "; ext=", ";isub=", "; isub="] {
            if let Some(base_prefix) = before_digits.strip_suffix(rfc) {
                let idx = base_prefix.len();
                return trimmed[..idx]
                    .trim_end_matches(|c: char| {
                        is_py_ws(c) || matches!(c, '!' | '?' | ',' | ';' | '|' | '/' | '-')
                    })
                    .trim_matches(is_py_ws);
            }
        }
        let stripped_sep =
            before_digits.trim_end_matches(|c: char| is_py_ws(c) || matches!(c, ':' | '-' | '=' | '#'));
        // Keyword extension: e.g. " ext. 104", "/x104", " poste 104", " Durchwahl 42"
        for kw in [
            "extension",
            "ext.",
            "ext",
            "xt.",
            "xt",
            "int.",
            "int",
            "interno",
            "ramal",
            "poste",
            "durchwahl",
            "dw",
            "доб.",
            "доб",
            "内線",
            "x.",
            "x",
        ] {
            if let Some(pre_kw) = stripped_sep.strip_suffix(kw) {
                if let Some(prev_ch) = pre_kw.chars().next_back() {
                    if is_py_ws(prev_ch)
                        || matches!(prev_ch, '/' | '|' | ',' | ';')
                        || prev_ch.is_ascii_digit()
                    {
                        let cut_idx = pre_kw
                            .trim_end_matches(|c: char| is_py_ws(c) || matches!(c, '/' | '|' | ',' | ';'))
                            .len();
                        return trimmed[..cut_idx]
                            .trim_end_matches(|c: char| {
                                is_py_ws(c) || matches!(c, '!' | '?' | ',' | ';' | '|' | '/' | '-')
                            })
                            .trim_matches(is_py_ws);
                    }
                }
            }
        }
        // Hash "#" or "," / ";" / "p" / "w" delimited extension
        let trimmed_ws = before_digits.trim_end_matches(is_py_ws);
        if let Some(pre_hash) = trimmed_ws.strip_suffix('#') {
            if let Some(prev_ch) = pre_hash.chars().next_back() {
                if prev_ch.is_ascii_digit()
                    || is_py_ws(prev_ch)
                    || matches!(prev_ch, '/' | '|' | ',' | ';')
                {
                    let cut_idx = pre_hash
                        .trim_end_matches(|c: char| is_py_ws(c) || matches!(c, '/' | '|' | ',' | ';'))
                        .len();
                    return trimmed[..cut_idx]
                        .trim_end_matches(|c: char| {
                            is_py_ws(c) || matches!(c, '!' | '?' | ',' | ';' | '|' | '/' | '-')
                        })
                        .trim_matches(is_py_ws);
                }
            }
        }
        let no_delim =
            before_digits.trim_end_matches(|c: char| is_py_ws(c) || matches!(c, ',' | ';' | 'p' | 'w'));
        if no_delim.len() < before_digits.len() {
            let delim_slice = &before_digits[no_delim.len()..];
            if delim_slice.contains([',', ';', 'p', 'w'])
                && no_delim.chars().next_back().is_some_and(|c| c.is_ascii_digit())
            {
                let has_comma_only = delim_slice.contains(',') && !delim_slice.contains([';', 'p', 'w']);
                let base_digits = no_delim.chars().filter(|c| c.is_ascii_digit()).count();
                if (!has_comma_only || (base_digits >= 10 && !no_delim.contains(',')))
                    && ext_len <= 7
                {
                    return trimmed[..no_delim.len()]
                        .trim_end_matches(|c: char| {
                            is_py_ws(c) || matches!(c, '!' | '?' | ',' | ';' | '|' | '/' | '-')
                        })
                        .trim_matches(is_py_ws);
                }
            }
        }
    }

    let tb = trimmed.as_bytes();
    if tb.len() >= 14
        && tb.len() <= 18
        && matches!(tb[0], b'2'..=b'9')
        && tb[1].is_ascii_digit()
        && tb[2].is_ascii_digit()
        && tb[3] == b'-'
        && matches!(tb[4], b'2'..=b'9')
        && tb[5].is_ascii_digit()
        && tb[6].is_ascii_digit()
        && tb[7] == b'-'
        && tb[8..12].iter().all(|b| b.is_ascii_digit())
    {
        if tb[12] == b'-' && tb[13..].iter().all(|b| b.is_ascii_digit()) {
            return &trimmed[..12];
        }
        if (15..=17).contains(&tb.len()) && tb[12..].iter().all(|b| b.is_ascii_digit()) {
            return &trimmed[..12];
        }
    }
    trimmed
}

/// Return True if a multi-phone segment represents a clean 10- or 11-digit NANP candidate.
fn is_clean_nanp_segment_rs(seg: &str) -> bool {
    let cleaned = strip_extension_single_rs(seg);
    let pure_digits: String = cleaned.chars().filter(|c| c.is_ascii_digit()).collect();
    let digits: String = if pure_digits.len() < 10
        && pure_digits.len() >= 3
        && has_vanity_word_rs(cleaned)
    {
        if let Some(first_digit_idx) = cleaned.find(|c: char| c.is_ascii_digit()) {
            fold_vanity_digits_rs(&cleaned[first_digit_idx..])
                .chars()
                .filter(|c| c.is_ascii_digit())
                .collect()
        } else {
            pure_digits
        }
    } else if cleaned.chars().any(|c| c.is_ascii_alphabetic()) {
        return false;
    } else {
        pure_digits
    };
    let db = digits.as_bytes();
    if db.len() == 10 && matches!(db[0], b'2'..=b'9') && matches!(db[3], b'2'..=b'9') {
        return true;
    }
    db.len() == 11 && db[0] == b'1' && matches!(db[1], b'2'..=b'9') && matches!(db[4], b'2'..=b'9')
}

fn starts_with_extension_marker_rs(after: &str) -> bool {
    if after.starts_with('#') {
        return true;
    }
    if let Some(rem) = after.strip_prefix("extension") {
        if rem.starts_with(|c: char| {
            c.is_ascii_digit() || is_py_ws(c) || matches!(c, ':' | '-' | '=' | '#' | '.')
        }) {
            return true;
        }
    }
    for prefix in [
        "ext.",
        "ext",
        "xt.",
        "xt",
        "int.",
        "int",
        "interno",
        "ramal",
        "poste",
        "durchwahl",
        "dw",
        "доб.",
        "доб",
        "内線",
        "x.",
        "x",
        "isub",
    ] {
        if let Some(rem) = after.strip_prefix(prefix) {
            if rem.starts_with(|c: char| {
                c.is_ascii_digit() || is_py_ws(c) || matches!(c, ':' | '-' | '=' | '#' | '.')
            }) {
                return true;
            }
        }
    }
    false
}

/// If input contains multiple complete phone numbers separated by ';', '/', '|', '&', ',', or whitespace, return the primary phone.
fn split_primary_phone_rs(input: &str) -> &str {
    let bytes = input.as_bytes();
    let mut split_indices = Vec::new();
    for (idx, &b) in bytes.iter().enumerate() {
        if b == b';' || b == b'/' || b == b'&' || b == b'|' {
            if b == b'/'
                && idx >= 2
                && idx + 1 < bytes.len()
                && bytes[idx - 2..idx] == *b"24"
                && bytes[idx + 1] == b'7'
                && (idx == 2 || !bytes[idx - 3].is_ascii_alphanumeric())
                && (idx + 2 == bytes.len() || !bytes[idx + 2].is_ascii_alphanumeric())
            {
                continue;
            }
            let after = to_ext_lower_preserving_bytes(input[idx + 1..].trim_start_matches(is_py_ws));
            if !starts_with_extension_marker_rs(&after) {
                split_indices.push(idx);
            }
        }
    }
    if let Some(&idx0) = split_indices.first() {
        let part0 = &input[..idx0];
        let part1 = if split_indices.len() >= 2 {
            &input[idx0 + 1..split_indices[1]]
        } else {
            &input[idx0 + 1..]
        };
        let p1_trim = part1.trim();
        let d0 = part0.chars().filter(|c| c.is_ascii_digit()).count();
        let d1 = p1_trim.chars().filter(|c| c.is_ascii_digit()).count();
        let has_alpha1 = p1_trim.chars().any(|c| c.is_ascii_alphabetic());
        if d0 >= 7 && (d1 >= 7 || (bytes[idx0] == b'/' && d0 >= 9 && (1..=6).contains(&d1) && !has_alpha1)) {
            return split_primary_phone_rs(part0.trim());
        }
    }
    if input.contains(',') {
        let mut comma_indices = Vec::new();
        for (idx, &b) in bytes.iter().enumerate() {
            if b == b',' {
                comma_indices.push(idx);
            }
        }
        for (i, &cidx) in comma_indices.iter().enumerate() {
            let p0 = &input[..cidx];
            let next_seg = if i + 1 < comma_indices.len() {
                &input[cidx + 1..comma_indices[i + 1]]
            } else {
                &input[cidx + 1..]
            };
            let d0 = p0.chars().filter(|c| c.is_ascii_digit()).count();
            let a0 = p0.chars().filter(|c| c.is_ascii_alphabetic()).count();
            let d1 = next_seg.chars().filter(|c| c.is_ascii_digit()).count();
            if (d0 >= 7 || (d0 >= 3 && d0 + a0 >= 7 && a0 >= 3)) && d1 >= 7 {
                let p0_sub = split_primary_phone_rs(p0.trim());
                if !is_clean_nanp_segment_rs(p0_sub) {
                    for j in i..comma_indices.len() {
                        let start = comma_indices[j] + 1;
                        let end = if j + 1 < comma_indices.len() {
                            comma_indices[j + 1]
                        } else {
                            input.len()
                        };
                        let alt_sub = split_primary_phone_rs(input[start..end].trim());
                        if is_clean_nanp_segment_rs(alt_sub) {
                            return alt_sub;
                        }
                    }
                }
                return p0_sub;
            }
        }
    }
    let t = input.trim();
    if !t.contains('+')
        && t.chars().filter(|c| c.is_ascii_digit()).count() == 20
        && t.chars()
            .all(|c| c.is_ascii_digit() || matches!(c, ' ' | '-' | '.' | '(' | ')'))
    {
        let mut d_count = 0usize;
        let mut tenth_end = 0usize;
        let mut first_digit = b'0';
        let mut eleventh_digit = b'0';
        for (idx, ch) in t.char_indices() {
            if ch.is_ascii_digit() {
                d_count += 1;
                if d_count == 1 {
                    first_digit = ch as u8;
                } else if d_count == 10 {
                    tenth_end = idx + 1;
                } else if d_count == 11 {
                    eleventh_digit = ch as u8;
                    break;
                }
            }
        }
        if matches!(first_digit, b'2'..=b'9')
            && matches!(eleventh_digit, b'2'..=b'9')
            && t[tenth_end..].starts_with(' ')
        {
            return t[..tenth_end].trim();
        }
    }
    let tb = t.as_bytes();
    if tb.len() >= 20
        && matches!(tb[0], b'2'..=b'9')
        && tb[1].is_ascii_digit()
        && tb[2].is_ascii_digit()
        && tb[3] == b'-'
        && matches!(tb[4], b'2'..=b'9')
        && tb[5].is_ascii_digit()
        && tb[6].is_ascii_digit()
        && tb[7] == b'-'
        && tb[8..12].iter().all(|b| b.is_ascii_digit())
        && tb[12] == b'-'
    {
        let rest = &t[13..];
        let rest_digits = rest.chars().filter(|c| c.is_ascii_digit()).count();
        if rest.chars().all(|c| c.is_ascii_digit() || c == '-') && (7..=10).contains(&rest_digits) {
            return &t[..12];
        }
    }
    input
}

/// Strip a leading URI scheme ("tel:") or conversational label ("Desk #2: ", "Office 2 - ") before the phone number.
fn strip_leading_label_rs(input: &str) -> &str {
    let mut s = input.trim_matches(is_py_ws);
    if s.get(..4).is_some_and(|p| p.eq_ignore_ascii_case("tel:")) {
        return s[4..].trim_start_matches(is_py_ws);
    }
    loop {
        let lower = s.to_ascii_lowercase();
        if let Some(colon_idx) = s.find(':') {
            let prefix = &s[..colon_idx];
            if colon_idx <= 26
                && prefix.starts_with(|c: char| c.is_ascii_alphabetic())
                && prefix.chars().all(|c| {
                    c.is_ascii_alphanumeric()
                        || is_py_ws(c)
                        || matches!(c, '.' | '/' | '&' | '_' | '\'' | '-' | '#')
                })
            {
                let after_colon = s[colon_idx + 1..].trim_matches(is_py_ws);
                if !after_colon.is_empty() && after_colon.chars().any(|c| c.is_ascii_digit()) {
                    s = after_colon;
                    continue;
                }
            }
        }
        let mut matched_kw = false;
        for kw in [
            "primary",
            "whatsapp",
            "contact",
            "direct",
            "mobile",
            "office",
            "phone",
            "main",
            "work",
            "cell",
            "desk",
            "line",
            "call",
            "home",
            "mob",
            "tel",
            "fax",
            "ph",
        ] {
            if let Some(after_kw) = lower.strip_prefix(kw) {
                let mut offset = kw.len();
                let mut rest = after_kw;
                if let Some(r_dot) = rest.strip_prefix('.') {
                    offset += 1;
                    rest = r_dot;
                }
                let ws_len = rest.len() - rest.trim_start().len();
                let after_ws = &rest[ws_len..];
                let mut next_start: Option<usize> = None;
                if let Some(r_col) = after_ws.strip_prefix([':', '-']) {
                    next_start =
                        Some(offset + ws_len + 1 + (r_col.len() - r_col.trim_start().len()));
                } else {
                    let (has_hash, after_hash) = if let Some(ah) = after_ws.strip_prefix('#') {
                        (true, ah)
                    } else {
                        (false, after_ws)
                    };
                    let num_len = after_hash
                        .chars()
                        .take_while(|c| c.is_ascii_digit())
                        .count();
                    if (1..=2).contains(&num_len) {
                        let after_num = &after_hash[num_len..];
                        let ws2 = after_num.len() - after_num.trim_start().len();
                        let after_ws2 = &after_num[ws2..];
                        if let Some(r_sep) = after_ws2.strip_prefix(':') {
                            let ws3 = r_sep.len() - r_sep.trim_start().len();
                            next_start = Some(
                                offset
                                    + ws_len
                                    + usize::from(has_hash)
                                    + num_len
                                    + ws2
                                    + 1
                                    + ws3,
                            );
                        } else if let Some(r_dash) = after_ws2.strip_prefix('-') {
                            let ws3 = r_dash.len() - r_dash.trim_start().len();
                            if has_hash || (ws2 > 0 && ws3 > 0) {
                                next_start = Some(
                                    offset
                                        + ws_len
                                        + usize::from(has_hash)
                                        + num_len
                                        + ws2
                                        + 1
                                        + ws3,
                                );
                            }
                        } else if has_hash && ws2 > 0 {
                            next_start =
                                Some(offset + ws_len + usize::from(has_hash) + num_len + ws2);
                        }
                    }
                    if next_start.is_none() && ws_len > 0 {
                        next_start = Some(offset + ws_len);
                    }
                }
                if let Some(ns) = next_start {
                    if ns < s.len() && s[ns..].chars().any(|c| c.is_ascii_digit()) {
                        s = s[ns..].trim_start();
                        matched_kw = true;
                        break;
                    }
                }
            }
        }
        if !matched_kw {
            break;
        }
    }
    s
}

/// Strip a trailing extension (e.g. ";ext=402", " ext. 402", " x104", " #104", ",104", "p104", "w104") from a phone string.
fn strip_extension_rs(input: &str) -> &str {
    let primary = split_primary_phone_rs(input);
    strip_extension_single_rs(primary)
}

/// Return True if input contains a vanity word or '401k' token.
fn has_vanity_word_rs(input: &str) -> bool {
    let mut run = 0usize;
    let mut prev_run = 0usize;
    for ch in input.chars() {
        if ch.is_ascii_alphabetic() {
            run += 1;
            if run >= 3 || ((1..=2).contains(&prev_run) && run >= 2) {
                return true;
            }
        } else if ch == '-' || ch == ' ' {
            prev_run = run;
            run = 0;
        } else {
            prev_run = 0;
            run = 0;
        }
    }
    has_401k_vanity_rs(input)
}

fn has_401k_vanity_rs(input: &str) -> bool {
    let lower = input.to_ascii_lowercase();
    for (idx, _) in lower.match_indices("401k") {
        let before_ok = idx == 0 || !lower.as_bytes()[idx - 1].is_ascii_alphanumeric();
        let after_idx = idx + 4;
        let after_ok =
            after_idx == lower.len() || !lower.as_bytes()[after_idx].is_ascii_alphanumeric();
        if before_ok && after_ok {
            let digits_before = lower[..idx].chars().filter(|c| c.is_ascii_digit()).count();
            if digits_before <= 7 {
                return true;
            }
        }
    }
    false
}

/// High-throughput batch E.164 normalizer for raw phone strings.
#[pyfunction]
pub fn standardize_batch_e164_rs(
    inputs: Vec<String>,
    default_calling_code: &str,
) -> Vec<Option<String>> {
    let default_cc = default_calling_code.trim();
    let default_cc = default_cc.strip_prefix('+').unwrap_or(default_cc);
    if default_cc.is_empty() || !default_cc.chars().all(|c| c.is_ascii_digit()) {
        return vec![None; inputs.len()];
    }
    inputs
        .into_iter()
        .map(|raw| {
            let cleaned_raw = strip_invisible_format_chars_rs(&raw);
            let float_stripped = strip_integral_float_suffix_rs(&cleaned_raw);
            let (folded, _) = fold_unicode_digits_rs(float_stripped);
            let no_ext = strip_extension_rs(&folded);
            if is_time_range_rs(no_ext) {
                return None;
            }
            let no_label = strip_leading_label_rs(no_ext);

            // Mirror Python decode_vanity_phone trailing alpha/label guard after 7+ digits:
            let mut digits_before_alpha = 0usize;
            let mut alpha_run = 0usize;
            let mut run_start_idx = 0usize;
            let mut truncate_idx = None;
            for (idx, ch) in no_label.char_indices() {
                if ch.is_ascii_digit() {
                    digits_before_alpha += 1;
                    alpha_run = 0;
                } else if ch.is_ascii_alphabetic() {
                    if alpha_run == 0 {
                        run_start_idx = idx;
                    }
                    alpha_run += 1;
                    if digits_before_alpha >= 7 && alpha_run == 3 {
                        let tail = no_label[run_start_idx..].trim_end();
                        let alpha_alnum = tail.chars().filter(|c| c.is_ascii_alphanumeric()).count();
                        let first_word: String = tail
                            .chars()
                            .take_while(|c| c.is_ascii_alphabetic())
                            .collect();
                        if digits_before_alpha >= 10
                            || digits_before_alpha + alpha_alnum > 11
                            || is_trailing_phone_label_rs(&first_word)
                        {
                            truncate_idx = Some(run_start_idx);
                            break;
                        }
                    }
                } else {
                    alpha_run = 0;
                }
            }
            let truncated = if let Some(t_idx) = truncate_idx {
                no_label[..t_idx].trim_end_matches(|c: char| {
                    is_py_ws(c) || matches!(c, '-' | '.' | '/' | ',' | ';' | ':' | '(' | '[' | '{' | '#')
                })
            } else {
                no_label
            };
            let no_paren_zero = strip_paren_zero_rs(truncated);
            let trimmed = no_paren_zero.trim_matches(is_py_ws);

            // Check if '+' appears before the first ASCII digit
            let mut has_plus = false;
            for ch in trimmed.chars() {
                if ch == '+' {
                    has_plus = true;
                    break;
                }
                if ch.is_ascii_digit() {
                    break;
                }
            }

            // Count pure ASCII digits first; fold vanity letters when < 10 digits exist or an early '401k' token is present
            let pure_digits: String = trimmed.chars().filter(|c| c.is_ascii_digit()).collect();
            let digits: String = if (pure_digits.len() < 10
                && pure_digits.len() >= 3
                && has_vanity_word_rs(trimmed))
                || has_401k_vanity_rs(trimmed)
            {
                if let Some(first_digit_idx) = trimmed.find(|c: char| c.is_ascii_digit()) {
                    fold_vanity_digits_rs(&trimmed[first_digit_idx..])
                        .chars()
                        .filter(|c| c.is_ascii_digit())
                        .collect()
                } else {
                    pure_digits
                }
            } else {
                pure_digits
            };

            if digits.len() < 7 || digits.len() > 15 {
                return None;
            }
            if has_plus {
                return Some(format!("+{digits}"));
            }
            if default_cc == "1" {
                if digits.len() == 10 {
                    return Some(format!("+1{digits}"));
                }
                if digits.len() == 11 && digits.starts_with('1') {
                    return Some(format!("+{digits}"));
                }
                if digits.len() == 11
                    && trimmed.chars().all(|c| c.is_ascii_digit())
                    && [
                        "01", "020", "023", "024", "028", "029", "071", "072", "073", "074",
                        "075", "077", "078", "079",
                    ]
                    .iter()
                    .any(|p| digits.starts_with(p))
                {
                    let nsn = &digits[1..];
                    return Some(format!("+44{nsn}"));
                }
                return None;
            } else if digits.starts_with('0') && digits.len() >= 8 && uses_zero_trunk_rs(default_cc)
            {
                let stripped_trunk = &digits[1..];
                let combined = format!("{default_cc}{stripped_trunk}");
                return if combined.len() <= 15 {
                    Some(format!("+{combined}"))
                } else {
                    None
                };
            }
            let combined = format!("{default_cc}{digits}");
            if combined.len() <= 15 {
                Some(format!("+{combined}"))
            } else {
                None
            }
        })
        .collect()
}

fn resolve_country_or_cc_rs(token: &str) -> Option<&'static str> {
    let trimmed = token.trim();
    if trimmed.is_empty() {
        return None;
    }
    let normalized = if let Some(rest) = trimmed.strip_prefix('+') {
        if !rest.chars().all(|c| c.is_ascii_digit()) {
            return None;
        }
        rest.to_string()
    } else {
        trimmed.to_ascii_uppercase()
    };
    match normalized.as_str() {
        "AG" | "AI" | "AS" | "BB" | "BM" | "BS" | "CA" | "DM" | "DO" | "GD" | "GU" | "JM" | "KN" | "KY" | "LC" | "MP" | "MS" | "PR" | "SX" | "TC" | "TT" | "UM" | "US" | "VC" | "VG" | "VI" | "AIA" | "ASM" | "ATG" | "BHS" | "BMU" | "BRB" | "CAN" | "CYM" | "DMA" | "DOM" | "GRD" | "GUM" | "JAM" | "KNA" | "LCA" | "MNP" | "MSR" | "PRI" | "SXM" | "TCA" | "TTO" | "UMI" | "USA" | "VCT" | "VGB" | "VIR" | "1" => Some("1"),
        "KZ" | "RU" | "KAZ" | "RUS" | "7" => Some("7"),
        "EG" | "EGY" | "20" => Some("20"),
        "ZA" | "ZAF" | "27" => Some("27"),
        "GR" | "GRC" | "30" => Some("30"),
        "NL" | "NLD" | "31" => Some("31"),
        "BE" | "BEL" | "32" => Some("32"),
        "FR" | "FRA" | "33" => Some("33"),
        "ES" | "ESP" | "34" => Some("34"),
        "HU" | "HUN" | "36" => Some("36"),
        "IT" | "VA" | "ITA" | "VAT" | "39" => Some("39"),
        "RO" | "ROU" | "40" => Some("40"),
        "CH" | "CHE" | "41" => Some("41"),
        "AT" | "AUT" | "43" => Some("43"),
        "GB" | "GG" | "IM" | "JE" | "UK" | "GBR" | "GGY" | "IMN" | "JEY" | "44" => Some("44"),
        "DK" | "DNK" | "45" => Some("45"),
        "SE" | "SWE" | "46" => Some("46"),
        "BV" | "NO" | "SJ" | "BVT" | "NOR" | "SJM" | "47" => Some("47"),
        "PL" | "POL" | "48" => Some("48"),
        "DE" | "DEU" | "49" => Some("49"),
        "PE" | "PER" | "51" => Some("51"),
        "MX" | "MEX" | "52" => Some("52"),
        "CU" | "CUB" | "53" => Some("53"),
        "AR" | "ARG" | "54" => Some("54"),
        "BR" | "BRA" | "55" => Some("55"),
        "CL" | "CHL" | "56" => Some("56"),
        "CO" | "COL" | "57" => Some("57"),
        "VE" | "VEN" | "58" => Some("58"),
        "MY" | "MYS" | "60" => Some("60"),
        "AU" | "CC" | "CX" | "HM" | "AUS" | "CCK" | "CXR" | "HMD" | "61" => Some("61"),
        "ID" | "IDN" | "62" => Some("62"),
        "PH" | "PHL" | "63" => Some("63"),
        "NZ" | "PN" | "NZL" | "PCN" | "64" => Some("64"),
        "SG" | "SGP" | "65" => Some("65"),
        "TH" | "THA" | "66" => Some("66"),
        "JP" | "JPN" | "81" => Some("81"),
        "KR" | "KOR" | "82" => Some("82"),
        "VN" | "VNM" | "84" => Some("84"),
        "CN" | "CHN" | "86" => Some("86"),
        "TR" | "TUR" | "90" => Some("90"),
        "IN" | "IND" | "91" => Some("91"),
        "PK" | "PAK" | "92" => Some("92"),
        "AF" | "AFG" | "93" => Some("93"),
        "LK" | "LKA" | "94" => Some("94"),
        "MM" | "MMR" | "95" => Some("95"),
        "IR" | "IRN" | "98" => Some("98"),
        "SS" | "SSD" | "211" => Some("211"),
        "EH" | "MA" | "ESH" | "MAR" | "212" => Some("212"),
        "DZ" | "DZA" | "213" => Some("213"),
        "TN" | "TUN" | "216" => Some("216"),
        "LY" | "LBY" | "218" => Some("218"),
        "GM" | "GMB" | "220" => Some("220"),
        "SN" | "SEN" | "221" => Some("221"),
        "MR" | "MRT" | "222" => Some("222"),
        "ML" | "MLI" | "223" => Some("223"),
        "GN" | "GIN" | "224" => Some("224"),
        "CI" | "CIV" | "225" => Some("225"),
        "BF" | "BFA" | "226" => Some("226"),
        "NE" | "NER" | "227" => Some("227"),
        "TG" | "TGO" | "228" => Some("228"),
        "BJ" | "BEN" | "229" => Some("229"),
        "MU" | "MUS" | "230" => Some("230"),
        "LR" | "LBR" | "231" => Some("231"),
        "SL" | "SLE" | "232" => Some("232"),
        "GH" | "GHA" | "233" => Some("233"),
        "NG" | "NGA" | "234" => Some("234"),
        "TD" | "TCD" | "235" => Some("235"),
        "CF" | "CAF" | "236" => Some("236"),
        "CM" | "CMR" | "237" => Some("237"),
        "CV" | "CPV" | "238" => Some("238"),
        "ST" | "STP" | "239" => Some("239"),
        "GQ" | "GNQ" | "240" => Some("240"),
        "GA" | "GAB" | "241" => Some("241"),
        "CG" | "COG" | "242" => Some("242"),
        "CD" | "COD" | "243" => Some("243"),
        "AO" | "AGO" | "244" => Some("244"),
        "GW" | "GNB" | "245" => Some("245"),
        "IO" | "IOT" | "246" => Some("246"),
        "AC" | "ASC" | "247" => Some("247"),
        "SC" | "SYC" | "248" => Some("248"),
        "SD" | "SDN" | "249" => Some("249"),
        "RW" | "RWA" | "250" => Some("250"),
        "ET" | "ETH" | "251" => Some("251"),
        "SO" | "SOM" | "252" => Some("252"),
        "DJ" | "DJI" | "253" => Some("253"),
        "KE" | "KEN" | "254" => Some("254"),
        "TZ" | "TZA" | "255" => Some("255"),
        "UG" | "UGA" | "256" => Some("256"),
        "BI" | "BDI" | "257" => Some("257"),
        "MZ" | "MOZ" | "258" => Some("258"),
        "ZM" | "ZMB" | "260" => Some("260"),
        "MG" | "MDG" | "261" => Some("261"),
        "RE" | "TF" | "YT" | "ATF" | "MYT" | "REU" | "262" => Some("262"),
        "ZW" | "ZWE" | "263" => Some("263"),
        "NA" | "NAM" | "264" => Some("264"),
        "MW" | "MWI" | "265" => Some("265"),
        "LS" | "LSO" | "266" => Some("266"),
        "BW" | "BWA" | "267" => Some("267"),
        "SZ" | "SWZ" | "268" => Some("268"),
        "KM" | "COM" | "269" => Some("269"),
        "SH" | "TA" | "SHN" | "TAA" | "290" => Some("290"),
        "ER" | "ERI" | "291" => Some("291"),
        "AW" | "ABW" | "297" => Some("297"),
        "FO" | "FRO" | "298" => Some("298"),
        "GL" | "GRL" | "299" => Some("299"),
        "GI" | "GIB" | "350" => Some("350"),
        "PT" | "PRT" | "351" => Some("351"),
        "LU" | "LUX" | "352" => Some("352"),
        "IE" | "IRL" | "353" => Some("353"),
        "IS" | "ISL" | "354" => Some("354"),
        "AL" | "ALB" | "355" => Some("355"),
        "MT" | "MLT" | "356" => Some("356"),
        "CY" | "CYP" | "357" => Some("357"),
        "AX" | "FI" | "ALA" | "FIN" | "358" => Some("358"),
        "BG" | "BGR" | "359" => Some("359"),
        "LT" | "LTU" | "370" => Some("370"),
        "LV" | "LVA" | "371" => Some("371"),
        "EE" | "EST" | "372" => Some("372"),
        "MD" | "MDA" | "373" => Some("373"),
        "AM" | "ARM" | "374" => Some("374"),
        "BY" | "BLR" | "375" => Some("375"),
        "AD" | "AND" | "376" => Some("376"),
        "MC" | "MCO" | "377" => Some("377"),
        "SM" | "SMR" | "378" => Some("378"),
        "UA" | "UKR" | "380" => Some("380"),
        "RS" | "SRB" | "381" => Some("381"),
        "ME" | "MNE" | "382" => Some("382"),
        "XK" | "XKX" | "383" => Some("383"),
        "HR" | "HRV" | "385" => Some("385"),
        "SI" | "SVN" | "386" => Some("386"),
        "BA" | "BIH" | "387" => Some("387"),
        "MK" | "MKD" | "389" => Some("389"),
        "CZ" | "CZE" | "420" => Some("420"),
        "SK" | "SVK" | "421" => Some("421"),
        "LI" | "LIE" | "423" => Some("423"),
        "FK" | "GS" | "FLK" | "SGS" | "500" => Some("500"),
        "BZ" | "BLZ" | "501" => Some("501"),
        "GT" | "GTM" | "502" => Some("502"),
        "SV" | "SLV" | "503" => Some("503"),
        "HN" | "HND" | "504" => Some("504"),
        "NI" | "NIC" | "505" => Some("505"),
        "CR" | "CRI" | "506" => Some("506"),
        "PA" | "PAN" | "507" => Some("507"),
        "PM" | "SPM" | "508" => Some("508"),
        "HT" | "HTI" | "509" => Some("509"),
        "BL" | "GP" | "MF" | "BLM" | "GLP" | "MAF" | "590" => Some("590"),
        "BO" | "BOL" | "591" => Some("591"),
        "GY" | "GUY" | "592" => Some("592"),
        "EC" | "ECU" | "593" => Some("593"),
        "GF" | "GUF" | "594" => Some("594"),
        "PY" | "PRY" | "595" => Some("595"),
        "MQ" | "MTQ" | "596" => Some("596"),
        "SR" | "SUR" | "597" => Some("597"),
        "UY" | "URY" | "598" => Some("598"),
        "BQ" | "CW" | "BES" | "CUW" | "599" => Some("599"),
        "TL" | "TLS" | "670" => Some("670"),
        "AQ" | "NF" | "ATA" | "NFK" | "672" => Some("672"),
        "BN" | "BRN" | "673" => Some("673"),
        "NR" | "NRU" | "674" => Some("674"),
        "PG" | "PNG" | "675" => Some("675"),
        "TO" | "TON" | "676" => Some("676"),
        "SB" | "SLB" | "677" => Some("677"),
        "VU" | "VUT" | "678" => Some("678"),
        "FJ" | "FJI" | "679" => Some("679"),
        "PW" | "PLW" | "680" => Some("680"),
        "WF" | "WLF" | "681" => Some("681"),
        "CK" | "COK" | "682" => Some("682"),
        "NU" | "NIU" | "683" => Some("683"),
        "WS" | "WSM" | "685" => Some("685"),
        "KI" | "KIR" | "686" => Some("686"),
        "NC" | "NCL" | "687" => Some("687"),
        "TV" | "TUV" | "688" => Some("688"),
        "PF" | "PYF" | "689" => Some("689"),
        "TK" | "TKL" | "690" => Some("690"),
        "FM" | "FSM" | "691" => Some("691"),
        "MH" | "MHL" | "692" => Some("692"),
        "KP" | "PRK" | "850" => Some("850"),
        "HK" | "HKG" | "852" => Some("852"),
        "MO" | "MAC" | "853" => Some("853"),
        "KH" | "KHM" | "855" => Some("855"),
        "LA" | "LAO" | "856" => Some("856"),
        "BD" | "BGD" | "880" => Some("880"),
        "TW" | "TWN" | "886" => Some("886"),
        "MV" | "MDV" | "960" => Some("960"),
        "LB" | "LBN" | "961" => Some("961"),
        "JO" | "JOR" | "962" => Some("962"),
        "SY" | "SYR" | "963" => Some("963"),
        "IQ" | "IRQ" | "964" => Some("964"),
        "KW" | "KWT" | "965" => Some("965"),
        "SA" | "SAU" | "966" => Some("966"),
        "YE" | "YEM" | "967" => Some("967"),
        "OM" | "OMN" | "968" => Some("968"),
        "PS" | "PSE" | "970" => Some("970"),
        "AE" | "ARE" | "971" => Some("971"),
        "IL" | "ISR" | "972" => Some("972"),
        "BH" | "BHR" | "973" => Some("973"),
        "QA" | "QAT" | "974" => Some("974"),
        "BT" | "BTN" | "975" => Some("975"),
        "MN" | "MNG" | "976" => Some("976"),
        "NP" | "NPL" | "977" => Some("977"),
        "TJ" | "TJK" | "992" => Some("992"),
        "TM" | "TKM" | "993" => Some("993"),
        "AZ" | "AZE" | "994" => Some("994"),
        "GE" | "GEO" | "995" => Some("995"),
        "KG" | "KGZ" | "996" => Some("996"),
        "UZ" | "UZB" | "998" => Some("998"),
        _ => None,
    }
}

#[pyfunction]
fn standardize_batch_with_country_rs(
    inputs: Vec<String>,
    countries: Vec<String>,
    default_calling_code: &str,
) -> Vec<Option<String>> {
    let default_cc = resolve_country_or_cc_rs(default_calling_code);
    inputs
        .into_iter()
        .enumerate()
        .map(|(i, raw)| {
            let tok = countries.get(i).map(|s| s.trim()).unwrap_or("");
            let cc = if tok.is_empty() {
                default_cc?
            } else {
                resolve_country_or_cc_rs(tok)?
            };
            let mut single = standardize_batch_e164_rs(vec![raw], cc);
            single.pop().flatten()
        })
        .collect()
}

#[inline]
fn soundex_code(c: char) -> char {
    match c {
        'B' | 'F' | 'P' | 'V' => '1',
        'C' | 'G' | 'J' | 'K' | 'Q' | 'S' | 'X' | 'Z' => '2',
        'D' | 'T' => '3',
        'L' => '4',
        'M' | 'N' => '5',
        'R' => '6',
        _ => '0',
    }
}

pub fn soundex(token: &str) -> String {
    let clean: Vec<char> = token
        .to_uppercase()
        .chars()
        .filter(|c| c.is_ascii_uppercase())
        .collect();

    let Some(&first) = clean.first() else {
        return String::new();
    };

    let mut code = String::with_capacity(4);
    code.push(first);
    let mut prev_code = soundex_code(first);

    for &c in &clean[1..] {
        let curr = soundex_code(c);
        if curr != '0' {
            if curr != prev_code {
                code.push(curr);
                if code.len() == 4 {
                    break;
                }
            }
            prev_code = curr;
        } else if matches!(c, 'A' | 'E' | 'I' | 'O' | 'U' | 'Y') {
            prev_code = '0';
        }
    }

    while code.len() < 4 {
        code.push('0');
    }
    code
}

#[pyfunction]
pub fn compute_soundex(token: &str) -> String {
    soundex(token)
}

pub fn damerau_levenshtein(s1: &str, s2: &str) -> usize {
    if s1 == s2 {
        return 0;
    }
    let chars1: Vec<char> = s1.chars().collect();
    let chars2: Vec<char> = s2.chars().collect();
    let len1 = chars1.len();
    let len2 = chars2.len();
    if len1 == 0 {
        return len2;
    }
    if len2 == 0 {
        return len1;
    }

    let inf = len1 + len2;
    let mut da: std::collections::HashMap<char, usize> = std::collections::HashMap::new();
    let mut h = vec![vec![0usize; len2 + 2]; len1 + 2];

    h[0][0] = inf;
    for i in 0..=len1 {
        h[i + 1][0] = inf;
        h[i + 1][1] = i;
    }
    for j in 0..=len2 {
        h[0][j + 1] = inf;
        h[1][j + 1] = j;
    }

    for i in 1..=len1 {
        let mut db = 0;
        for j in 1..=len2 {
            let i1 = *da.get(&chars2[j - 1]).unwrap_or(&0);
            let j1 = db;
            let cost = if chars1[i - 1] == chars2[j - 1] {
                db = j;
                0
            } else {
                1
            };

            let deletion = h[i][j + 1] + 1;
            let insertion = h[i + 1][j] + 1;
            let substitution = h[i][j] + cost;
            let transposition = h[i1][j1] + (i - i1 - 1) + 1 + (j - j1 - 1);

            h[i + 1][j + 1] = deletion.min(insertion).min(substitution).min(transposition);
        }
        da.insert(chars1[i - 1], i);
    }

    h[len1 + 1][len2 + 1]
}

fn fold_latin_diacritics_to_chars(input: &str) -> Vec<char> {
    let mut out = Vec::with_capacity(input.len() + 8);
    for ch in input.chars() {
        match ch {
            'ß' => out.extend_from_slice(&['s', 's']),
            'ẞ' => out.extend_from_slice(&['S', 'S']),
            'æ' | 'ǣ' | 'ǽ' => out.extend_from_slice(&['a', 'e']),
            'Æ' | 'Ǣ' | 'Ǽ' => out.extend_from_slice(&['A', 'E']),
            'œ' => out.extend_from_slice(&['o', 'e']),
            'Œ' => out.extend_from_slice(&['O', 'E']),
            'þ' => out.extend_from_slice(&['t', 'h']),
            'Þ' => out.extend_from_slice(&['T', 'H']),
            'Ǆ' | 'Ǳ' => out.extend_from_slice(&['D', 'Z']),
            'ǅ' | 'ǲ' => out.extend_from_slice(&['D', 'z']),
            'ǆ' | 'ǳ' => out.extend_from_slice(&['d', 'z']),
            'Ĳ' => out.extend_from_slice(&['I', 'J']),
            'ĳ' => out.extend_from_slice(&['i', 'j']),
            'Ǉ' => out.extend_from_slice(&['L', 'J']),
            'ǈ' => out.extend_from_slice(&['L', 'j']),
            'ǉ' => out.extend_from_slice(&['l', 'j']),
            'Ǌ' => out.extend_from_slice(&['N', 'J']),
            'ǋ' => out.extend_from_slice(&['N', 'j']),
            'ǌ' => out.extend_from_slice(&['n', 'j']),
            'Ŀ' => out.extend_from_slice(&['L', '\u{00b7}']),
            'ŀ' => out.extend_from_slice(&['l', '\u{00b7}']),
            'ẚ' => out.extend_from_slice(&['a', '\u{02be}']),
            'ŉ' => out.extend_from_slice(&['\u{02bc}', 'n']),
            'à' | 'á' | 'â' | 'ã' | 'ä' | 'å' | 'ā' | 'ă' | 'ą' | 'ǎ' | 'ǟ' | 'ǡ' | 'ǻ'
            | 'ȁ' | 'ȃ' | 'ȧ' | 'ḁ' | 'ạ' | 'ả' | 'ấ' | 'ầ' | 'ẩ' | 'ẫ' | 'ậ' | 'ắ' | 'ằ'
            | 'ẳ' | 'ẵ' | 'ặ' => out.push('a'),
            'À' | 'Á' | 'Â' | 'Ã' | 'Ä' | 'Å' | 'Ā' | 'Ă' | 'Ą' | 'Ǎ' | 'Ǟ' | 'Ǡ' | 'Ǻ'
            | 'Ȁ' | 'Ȃ' | 'Ȧ' | 'Ḁ' | 'Ạ' | 'Ả' | 'Ấ' | 'Ầ' | 'Ẩ' | 'Ẫ' | 'Ậ' | 'Ắ' | 'Ằ'
            | 'Ẳ' | 'Ẵ' | 'Ặ' => out.push('A'),
            'ḃ' | 'ḅ' | 'ḇ' => out.push('b'),
            'Ḃ' | 'Ḅ' | 'Ḇ' => out.push('B'),
            'ç' | 'ć' | 'č' | 'ĉ' | 'ċ' | 'ḉ' => out.push('c'),
            'Ç' | 'Ć' | 'Č' | 'Ĉ' | 'Ċ' | 'Ḉ' => out.push('C'),
            'đ' | 'ð' | 'ď' | 'ḋ' | 'ḍ' | 'ḏ' | 'ḑ' | 'ḓ' => out.push('d'),
            'Đ' | 'Ð' | 'Ď' | 'Ḋ' | 'Ḍ' | 'Ḏ' | 'Ḑ' | 'Ḓ' => out.push('D'),
            'è' | 'é' | 'ê' | 'ë' | 'ē' | 'ĕ' | 'ė' | 'ę' | 'ě' | 'ȅ' | 'ȇ' | 'ȩ' | 'ḕ'
            | 'ḗ' | 'ḙ' | 'ḛ' | 'ḝ' | 'ẹ' | 'ẻ' | 'ẽ' | 'ế' | 'ề' | 'ể' | 'ễ' | 'ệ' => {
                out.push('e')
            }
            'È' | 'É' | 'Ê' | 'Ë' | 'Ē' | 'Ĕ' | 'Ė' | 'Ę' | 'Ě' | 'Ȅ' | 'Ȇ' | 'Ȩ' | 'Ḕ'
            | 'Ḗ' | 'Ḙ' | 'Ḛ' | 'Ḝ' | 'Ẹ' | 'Ẻ' | 'Ẽ' | 'Ế' | 'Ề' | 'Ể' | 'Ễ' | 'Ệ' => {
                out.push('E')
            }
            'ḟ' => out.push('f'),
            'Ḟ' => out.push('F'),
            'ğ' | 'ĝ' | 'ġ' | 'ģ' | 'ǧ' | 'ǵ' | 'ḡ' => out.push('g'),
            'Ğ' | 'Ĝ' | 'Ġ' | 'Ģ' | 'Ǧ' | 'Ǵ' | 'Ḡ' => out.push('G'),
            'ħ' | 'ĥ' | 'ȟ' | 'ḣ' | 'ḥ' | 'ḧ' | 'ḩ' | 'ḫ' | 'ẖ' => out.push('h'),
            'Ħ' | 'Ĥ' | 'Ȟ' | 'Ḣ' | 'Ḥ' | 'Ḧ' | 'Ḩ' | 'Ḫ' => out.push('H'),
            'ì' | 'í' | 'î' | 'ï' | 'ĩ' | 'ī' | 'ĭ' | 'į' | 'ǐ' | 'ȉ' | 'ȋ' | 'ḭ' | 'ḯ'
            | 'ỉ' | 'ị' => out.push('i'),
            'Ì' | 'Í' | 'Î' | 'Ï' | 'Ĩ' | 'Ī' | 'Ĭ' | 'Į' | 'İ' | 'Ǐ' | 'Ȉ' | 'Ȋ' | 'Ḭ'
            | 'Ḯ' | 'Ỉ' | 'Ị' => out.push('I'),
            'ĵ' | 'ǰ' => out.push('j'),
            'Ĵ' => out.push('J'),
            'ķ' | 'ǩ' | 'ḱ' | 'ḳ' | 'ḵ' => out.push('k'),
            'Ķ' | 'Ǩ' | 'Ḱ' | 'Ḳ' | 'Ḵ' => out.push('K'),
            'ł' | 'ľ' | 'ĺ' | 'ļ' | 'ḷ' | 'ḹ' | 'ḻ' | 'ḽ' => out.push('l'),
            'Ł' | 'Ľ' | 'Ĺ' | 'Ļ' | 'Ḷ' | 'Ḹ' | 'Ḻ' | 'Ḽ' => out.push('L'),
            'ḿ' | 'ṁ' | 'ṃ' => out.push('m'),
            'Ḿ' | 'Ṁ' | 'Ṃ' => out.push('M'),
            'ñ' | 'ń' | 'ň' | 'ņ' | 'ǹ' | 'ṅ' | 'ṇ' | 'ṉ' | 'ṋ' => out.push('n'),
            'Ñ' | 'Ń' | 'Ň' | 'Ņ' | 'Ǹ' | 'Ṅ' | 'Ṇ' | 'Ṉ' | 'Ṋ' => out.push('N'),
            'ò' | 'ó' | 'ô' | 'õ' | 'ö' | 'ø' | 'ǿ' | 'ō' | 'ŏ' | 'ő' | 'ơ' | 'ǒ' | 'ǫ'
            | 'ǭ' | 'ȍ' | 'ȏ' | 'ȫ' | 'ȭ' | 'ȯ' | 'ȱ' | 'ṍ' | 'ṏ' | 'ṑ' | 'ṓ' | 'ọ' | 'ỏ'
            | 'ố' | 'ồ' | 'ổ' | 'ỗ' | 'ộ' | 'ớ' | 'ờ' | 'ở' | 'ỡ' | 'ợ' => out.push('o'),
            'Ò' | 'Ó' | 'Ô' | 'Õ' | 'Ö' | 'Ø' | 'Ǿ' | 'Ō' | 'Ŏ' | 'Ő' | 'Ơ' | 'Ǒ' | 'Ǫ'
            | 'Ǭ' | 'Ȍ' | 'Ȏ' | 'Ȫ' | 'Ȭ' | 'Ȯ' | 'Ȱ' | 'Ṍ' | 'Ṏ' | 'Ṑ' | 'Ṓ' | 'Ọ' | 'Ỏ'
            | 'Ố' | 'Ồ' | 'Ổ' | 'Ỗ' | 'Ộ' | 'Ớ' | 'Ờ' | 'Ở' | 'Ỡ' | 'Ợ' => out.push('O'),
            'ṕ' | 'ṗ' => out.push('p'),
            'Ṕ' | 'Ṗ' => out.push('P'),
            'ř' | 'ŕ' | 'ŗ' | 'ȑ' | 'ȓ' | 'ṙ' | 'ṛ' | 'ṝ' | 'ṟ' => out.push('r'),
            'Ř' | 'Ŕ' | 'Ŗ' | 'Ȑ' | 'Ȓ' | 'Ṙ' | 'Ṛ' | 'Ṝ' | 'Ṟ' => out.push('R'),
            'š' | 'ś' | 'ŝ' | 'ş' | 'ș' | 'ſ' | 'ṡ' | 'ṣ' | 'ṥ' | 'ṧ' | 'ṩ' | 'ẛ' => {
                out.push('s')
            }
            'Š' | 'Ś' | 'Ŝ' | 'Ş' | 'Ș' | 'Ṡ' | 'Ṣ' | 'Ṥ' | 'Ṧ' | 'Ṩ' => out.push('S'),
            'ť' | 'ţ' | 'ț' | 'ṫ' | 'ṭ' | 'ṯ' | 'ṱ' | 'ẗ' => out.push('t'),
            'Ť' | 'Ţ' | 'Ț' | 'Ṫ' | 'Ṭ' | 'Ṯ' | 'Ṱ' => out.push('T'),
            'ù' | 'ú' | 'û' | 'ü' | 'ũ' | 'ū' | 'ŭ' | 'ů' | 'ű' | 'ų' | 'ư' | 'ǔ' | 'ǖ'
            | 'ǘ' | 'ǚ' | 'ǜ' | 'ȕ' | 'ȗ' | 'ṳ' | 'ṵ' | 'ṷ' | 'ṹ' | 'ṻ' | 'ụ' | 'ủ' | 'ứ'
            | 'ừ' | 'ử' | 'ữ' | 'ự' => out.push('u'),
            'Ù' | 'Ú' | 'Û' | 'Ü' | 'Ũ' | 'Ū' | 'Ŭ' | 'Ů' | 'Ű' | 'Ų' | 'Ư' | 'Ǔ' | 'Ǖ'
            | 'Ǘ' | 'Ǚ' | 'Ǜ' | 'Ȕ' | 'Ȗ' | 'Ṳ' | 'Ṵ' | 'Ṷ' | 'Ṹ' | 'Ṻ' | 'Ụ' | 'Ủ' | 'Ứ'
            | 'Ừ' | 'Ử' | 'Ữ' | 'Ự' => out.push('U'),
            'ṽ' | 'ṿ' => out.push('v'),
            'Ṽ' | 'Ṿ' => out.push('V'),
            'ŵ' | 'ẁ' | 'ẃ' | 'ẅ' | 'ẇ' | 'ẉ' | 'ẘ' => out.push('w'),
            'Ŵ' | 'Ẁ' | 'Ẃ' | 'Ẅ' | 'Ẇ' | 'Ẉ' => out.push('W'),
            'ẋ' | 'ẍ' => out.push('x'),
            'Ẋ' | 'Ẍ' => out.push('X'),
            'ý' | 'ÿ' | 'ŷ' | 'ȳ' | 'ẏ' | 'ẙ' | 'ỳ' | 'ỵ' | 'ỷ' | 'ỹ' => out.push('y'),
            'Ý' | 'Ÿ' | 'Ŷ' | 'Ȳ' | 'Ẏ' | 'Ỳ' | 'Ỵ' | 'Ỷ' | 'Ỹ' => out.push('Y'),
            'ž' | 'ź' | 'ż' | 'ẑ' | 'ẓ' | 'ẕ' => out.push('z'),
            'Ž' | 'Ź' | 'Ż' | 'Ẑ' | 'Ẓ' | 'Ẕ' => out.push('Z'),
            'Ǯ' => out.push('Ʒ'),
            'ǯ' => out.push('ʒ'),
            '\u{0300}'..='\u{036F}'
            | '\u{1AB0}'..='\u{1AFF}'
            | '\u{1DC0}'..='\u{1DFF}'
            | '\u{20D0}'..='\u{20FF}'
            | '\u{FE20}'..='\u{FE2F}' => {}
            _ => out.push(ch),
        }
    }
    out
}

#[pyfunction]
pub fn fold_latin_diacritics_rs(input: &str) -> String {
    if input.is_ascii() {
        return input.to_string();
    }
    fold_latin_diacritics_to_chars(input).into_iter().collect()
}

#[inline(always)]
pub fn is_company_extra_combining_mark(ch: char) -> bool {
    matches!(
        ch as u32,
        0x0898..=0x089F
            | 0x08CA..=0x08D3
            | 0x08E0..=0x08E1
            | 0x08EA..=0x08EF
            | 0x093C
            | 0x0951..=0x0954
            | 0x09BC
            | 0x0A3C
            | 0x0ABC
            | 0x0B3C
            | 0x0CBC
            | 0x0D3B..=0x0D3C
            | 0x0DCA
            | 0x0E47..=0x0E4C
            | 0x0E4E
            | 0x0EBA
            | 0x0EC8..=0x0ECC
            | 0x0F18..=0x0F19
            | 0x0F35
            | 0x0F37
            | 0x0F39
            | 0x0F3E..=0x0F3F
            | 0x0F84
            | 0x0F86..=0x0F87
            | 0x0FC6
            | 0x1037
            | 0x1039..=0x103A
            | 0x135D..=0x135F
            | 0x1714
            | 0x1734
            | 0x17B4..=0x17B5
            | 0x17C9..=0x17D3
            | 0x17DD
            | 0x180B..=0x180D
            | 0x1939..=0x193B
            | 0x1A60
            | 0x1A75..=0x1A7C
            | 0x1A7F
            | 0x1B34
            | 0x1B44
            | 0x1B6B..=0x1B73
            | 0x1BAA
            | 0x1BE6
            | 0x1BF2..=0x1BF3
            | 0x1C37
            | 0x1CD0..=0x1CD2
            | 0x1CD4..=0x1CE8
            | 0x1CED
            | 0x1CF4
            | 0x1CF7..=0x1CF9
            | 0x2118
            | 0x2D7F
            | 0x3099..=0x309A
            | 0x31D0..=0x31E3
            | 0xA66F
            | 0xA67C..=0xA67D
            | 0xA6F0..=0xA6F1
            | 0xA806
            | 0xA82C
            | 0xA8C4
            | 0xA8E0..=0xA8F1
            | 0xA92B..=0xA92D
            | 0xA953
            | 0xA9B3
            | 0xA9C0
            | 0xAABF
            | 0xAAC1
            | 0xAAF6
            | 0xAB5B
            | 0xABEC..=0xABED
            | 0xFE00..=0xFE0F
    )
}

#[inline(always)]
pub fn is_company_word_char(ch: char) -> bool {
    if ch.is_ascii() {
        ch.is_ascii_alphanumeric() || ch == '_'
    } else {
        ch.is_alphanumeric() || is_company_extra_combining_mark(ch)
    }
}

fn starts_as_slash(chars: &[char], idx: usize) -> bool {
    let n = chars.len();
    if idx >= n || (chars[idx] != 'A' && chars[idx] != 'a') {
        return false;
    }
    let mut k = idx + 1;
    while k < n && is_py_ws(chars[k]) {
        k += 1;
    }
    if k >= n || chars[k] != '/' {
        return false;
    }
    k += 1;
    while k < n && is_py_ws(chars[k]) {
        k += 1;
    }
    k < n
        && (chars[k] == 'S' || chars[k] == 's')
        && (k + 1 == n || !is_company_word_char(chars[k + 1]))
}

#[pyfunction]
pub fn normalize_company_tokens_rs(input: &str) -> (Vec<String>, bool, bool) {
    let chars: Vec<char> = fold_latin_diacritics_to_chars(input);
    let n = chars.len();
    let mut stage1 = String::with_capacity(input.len() + 16);
    let mut amp_normalized = false;
    let mut init_collapsed = false;

    let mut i = 0;
    while i < n {
        let ch = chars[i];
        let prev_is_word = i > 0 && is_company_word_char(chars[i - 1]);
        let prev_is_alnum = i > 0 && chars[i - 1].is_ascii_alphanumeric();

        // 1. Check \bA\s*/\s*S\b (Danish/Norwegian A/S legal form)
        if !prev_is_word && (ch == 'A' || ch == 'a') {
            let mut j = i + 1;
            while j < n && is_py_ws(chars[j]) {
                j += 1;
            }
            if j < n && chars[j] == '/' {
                j += 1;
                while j < n && is_py_ws(chars[j]) {
                    j += 1;
                }
                if j < n
                    && (chars[j] == 'S' || chars[j] == 's')
                    && (j + 1 == n || !is_company_word_char(chars[j + 1]))
                {
                    stage1.push_str(" AS ");
                    i = j + 1;
                    continue;
                }
            }
        }

        // 2. Check & or +
        if ch == '&' || ch == '+' {
            stage1.push_str(" AND ");
            amp_normalized = true;
            i += 1;
            continue;
        }

        // 3. Check dotted initialisms: (?<![A-Za-z0-9])(?:(?:[A-Za-z]\.\s*){2,}(?:[A-Za-z](?![A-Za-z0-9.]))?|[A-Za-z]\.[A-Za-z](?![A-Za-z0-9.]))
        if !prev_is_alnum && ch.is_ascii_alphabetic() && i + 1 < n && chars[i + 1] == '.' {
            let mut j = i;
            let mut dot_count = 0usize;
            let mut letters = String::new();
            while j + 1 < n && chars[j].is_ascii_alphabetic() && chars[j + 1] == '.' {
                letters.push(chars[j].to_ascii_uppercase());
                dot_count += 1;
                j += 2;
                while j < n && is_py_ws(chars[j]) {
                    j += 1;
                }
            }
            if dot_count >= 2 {
                if !starts_as_slash(&chars, j)
                    && j < n
                    && chars[j].is_ascii_alphabetic()
                    && (j + 1 == n
                        || (!chars[j + 1].is_ascii_alphanumeric() && chars[j + 1] != '.'))
                {
                    letters.push(chars[j].to_ascii_uppercase());
                    j += 1;
                }
                stage1.push(' ');
                stage1.push_str(&letters);
                stage1.push(' ');
                init_collapsed = true;
                i = j;
                continue;
            } else if dot_count == 1
                && j == i + 2
                && !starts_as_slash(&chars, j)
                && j < n
                && chars[j].is_ascii_alphabetic()
                && (j + 1 == n || (!chars[j + 1].is_ascii_alphanumeric() && chars[j + 1] != '.'))
            {
                letters.push(chars[j].to_ascii_uppercase());
                stage1.push(' ');
                stage1.push_str(&letters);
                stage1.push(' ');
                init_collapsed = true;
                i = j + 1;
                continue;
            }
        }

        stage1.push(ch);
        i += 1;
    }

    // 4. Split on non-word characters and uppercase tokens
    let mut raw_tokens: Vec<String> = Vec::new();
    let mut current = String::new();
    for ch in stage1.chars() {
        if is_company_word_char(ch) {
            match ch {
                '\u{019B}' => current.push('\u{019B}'),
                '\u{0264}' => current.push('\u{0264}'),
                '\u{1c8a}' => current.push('\u{1c8a}'),
                '\u{a7cd}' => current.push('\u{a7cd}'),
                '\u{a7db}' => current.push('\u{a7db}'),
                _ => {
                    for up in ch.to_uppercase() {
                        current.push(up);
                    }
                }
            }
        } else if !current.is_empty() {
            raw_tokens.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        raw_tokens.push(current);
    }

    // 5. Collapse consecutive single-letter alphabetic tokens
    let mut collapsed: Vec<String> = Vec::with_capacity(raw_tokens.len());
    let mut idx = 0;
    let m = raw_tokens.len();
    let is_single_alpha = |s: &str| -> bool {
        s.len() == 1 && s.as_bytes()[0].is_ascii_alphabetic()
    };
    while idx < m {
        if is_single_alpha(&raw_tokens[idx])
            && idx + 1 < m
            && is_single_alpha(&raw_tokens[idx + 1])
        {
            let mut merged = raw_tokens[idx].clone();
            let mut k = idx + 1;
            while k < m && is_single_alpha(&raw_tokens[k]) {
                merged.push_str(&raw_tokens[k]);
                k += 1;
            }
            collapsed.push(merged);
            init_collapsed = true;
            idx = k;
        } else {
            collapsed.push(raw_tokens[idx].clone());
            idx += 1;
        }
    }

    (collapsed, amp_normalized, init_collapsed)
}

#[pyfunction]
pub fn normalize_batch_company_tokens_rs(
    inputs: Vec<String>,
) -> Vec<(Vec<String>, bool, bool)> {
    inputs
        .into_iter()
        .map(|s| normalize_company_tokens_rs(&s))
        .collect()
}

#[pyfunction]
pub fn get_capabilities(py: Python<'_>) -> PyResult<Bound<'_, PyDict>> {
    let dict = PyDict::new(py);
    dict.set_item("engine", "Rust_PyO3")?;
    dict.set_item("is_native", true)?;
    dict.set_item("version", VERSION)?;
    dict.set_item("pure_python", false)?;
    dict.set_item(
        "native_functions",
        vec![
            "compute_soundex",
            "damerau_levenshtein_distance_rs",
            "fold_latin_diacritics_rs",
            "normalize_company_tokens_rs",
            "normalize_batch_company_tokens_rs",
            "fold_vanity_digits_rs",
            "fold_unicode_digits_rs",
            "extract_digits_rs",
            "standardize_batch_e164_rs",
            "standardize_batch_with_country_rs",
        ],
    )?;
    Ok(dict)
}

fn register_all_functions(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(fold_vanity_digits_rs, m)?)?;
    m.add_function(wrap_pyfunction!(fold_unicode_digits_rs, m)?)?;
    m.add_function(wrap_pyfunction!(extract_digits_rs, m)?)?;
    m.add_function(wrap_pyfunction!(damerau_levenshtein_distance_rs, m)?)?;
    m.add_function(wrap_pyfunction!(standardize_batch_e164_rs, m)?)?;
    m.add_function(wrap_pyfunction!(standardize_batch_with_country_rs, m)?)?;
    m.add_function(wrap_pyfunction!(compute_soundex, m)?)?;
    m.add_function(wrap_pyfunction!(fold_latin_diacritics_rs, m)?)?;
    m.add_function(wrap_pyfunction!(normalize_company_tokens_rs, m)?)?;
    m.add_function(wrap_pyfunction!(normalize_batch_company_tokens_rs, m)?)?;
    m.add_function(wrap_pyfunction!(get_capabilities, m)?)?;
    Ok(())
}

#[pymodule]
fn _entity_standardizer_rs(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_all_functions(m)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_fold_vanity_digits() {
        assert_eq!(fold_vanity_digits_rs("1-800-FLOWERS"), "1-800-3569377");
        assert_eq!(fold_vanity_digits_rs("TAX-HELP"), "829-4357");
    }

    #[test]
    fn test_fold_unicode_digits() {
        let (folded, changed) = fold_unicode_digits_rs("＋８１ ３-１２３４-５６７８");
        assert!(changed);
        assert_eq!(folded, "+81 3-1234-5678");
        let (same, ch2) = fold_unicode_digits_rs("+1 415-555-2671");
        assert!(!ch2);
        assert_eq!(same, "+1 415-555-2671");
    }

    #[test]
    fn test_damerau_levenshtein() {
        assert_eq!(damerau_levenshtein_distance_rs("4155552671", "4155552671"), 0);
        assert_eq!(damerau_levenshtein_distance_rs("4155552671", "4155552617"), 1);
        assert_eq!(damerau_levenshtein_distance_rs("4155552671", "4155552672"), 1);
    }

    #[test]
    fn test_extract_digits_and_batch() {
        assert_eq!(extract_digits_rs("+1 (415) 555-2671"), "14155552671");
        let out = standardize_batch_e164_rs(
            vec![
                "(415) 555-2671".to_string(),
                "1-212-555-0199".to_string(),
                "+44 (0) 20 7946 0912 ext. 402".to_string(),
                "Phone 1: +44 20 7946 0912,104".to_string(),
                "+1 415-555-2671p104".to_string(),
                "1-800-FLOWERS".to_string(),
                "123".to_string(),
                "8:00AM - 6:00PM".to_string(),
                "919-977-7741 EXT1001".to_string(),
                "804-802-4955X6055".to_string(),
                "(844) PLAN4IT".to_string(),
                "818,985,2OOO         ,,,,,,".to_string(),
                "212-555-1234 / 212-555-5678".to_string(),
                "212-555-1234, 212-555-5678".to_string(),
                "5853254140,5854358032".to_string(),
                "2149237666,5122220140ext7733,6309242400".to_string(),
                "800.366.7266 | ext. 3211".to_string(),
                "6032262004#233,6179472393".to_string(),
                "1800TAXSKI,9097848831".to_string(),
                "7174362144ext25025,7176676902".to_string(),
                "2125551234ext101".to_string(),
                "4155552671ext9999".to_string(),
                "2125551234xt101".to_string(),
                "5853254140,5854358032;2125551234".to_string(),
                "5853254140,5854358032/2125551234".to_string(),
                "5853254140,5854358032|2125551234".to_string(),
                "1,800,555,1212".to_string(),
                "818,985,2000".to_string(),
                "#2125551234".to_string(),
                "2125551234FOOBAR".to_string(),
                "1956468217,8307763662,9564682169".to_string(),
                "212 937 8444 917 363 9568".to_string(),
                "786 244-7346 786 458-8491".to_string(),
                "877-6EN-CORE".to_string(),
                "855-508-401k".to_string(),
                "860-521-401k".to_string(),
                "415-984-1915-1".to_string(),
                "415-984-1915-1921".to_string(),
                "315-627-0474225".to_string(),
                "800-965-2576-949-365-177".to_string(),
                "312-558-9400-800-969-3987".to_string(),
                "212-687-5650-6246633423".to_string(),
                "01212345678".to_string(),
                "02079460912".to_string(),
                "212-555-0199;x123".to_string(),
                "212-555-0199;xt123".to_string(),
                "212-555-0199;xt. 45".to_string(),
                "212-555-0199,x123".to_string(),
                "212-555-0199|x123".to_string(),
                "+298 123456;ext. 45".to_string(),
                "212-555-0199; x123; 415-555-2671".to_string(),
            ],
            "1",
        );
        assert_eq!(
            out,
            vec![
                Some("+14155552671".to_string()),
                Some("+12125550199".to_string()),
                Some("+442079460912".to_string()),
                Some("+442079460912".to_string()),
                Some("+14155552671".to_string()),
                Some("+18003569377".to_string()),
                None,
                None,
                Some("+19199777741".to_string()),
                Some("+18048024955".to_string()),
                Some("+18447526448".to_string()),
                Some("+18189852666".to_string()),
                Some("+12125551234".to_string()),
                Some("+12125551234".to_string()),
                Some("+15853254140".to_string()),
                Some("+12149237666".to_string()),
                Some("+18003667266".to_string()),
                Some("+16032262004".to_string()),
                Some("+19097848831".to_string()),
                Some("+17174362144".to_string()),
                Some("+12125551234".to_string()),
                Some("+14155552671".to_string()),
                Some("+12125551234".to_string()),
                Some("+15853254140".to_string()),
                Some("+15853254140".to_string()),
                Some("+15853254140".to_string()),
                Some("+18005551212".to_string()),
                Some("+18189852000".to_string()),
                Some("+12125551234".to_string()),
                Some("+12125551234".to_string()),
                Some("+18307763662".to_string()),
                Some("+12129378444".to_string()),
                Some("+17862447346".to_string()),
                Some("+18776362673".to_string()),
                Some("+18555084015".to_string()),
                Some("+18605214015".to_string()),
                Some("+14159841915".to_string()),
                Some("+14159841915".to_string()),
                Some("+13156270474".to_string()),
                Some("+18009652576".to_string()),
                Some("+13125589400".to_string()),
                Some("+12126875650".to_string()),
                Some("+441212345678".to_string()),
                Some("+442079460912".to_string()),
                Some("+12125550199".to_string()),
                Some("+12125550199".to_string()),
                Some("+12125550199".to_string()),
                Some("+12125550199".to_string()),
                Some("+12125550199".to_string()),
                Some("+298123456".to_string()),
                Some("+12125550199".to_string()),
            ]
        );
    }

    #[test]
    fn test_soundex_standard_names() {
        assert_eq!(soundex("Robert"), "R163");
        assert_eq!(soundex("Rupert"), "R163");
        assert_eq!(soundex("Rubin"), "R150");
        assert_eq!(soundex("Washington"), "W252");
    }

    #[test]
    fn test_soundex_ashcraft_tymczak_pfister() {
        assert_eq!(soundex("Ashcraft"), "A261");
        assert_eq!(soundex("Ashcroft"), "A261");
        assert_eq!(soundex("Tymczak"), "T522");
        assert_eq!(soundex("Pfister"), "P236");
    }

    #[test]
    fn test_soundex_edge_cases() {
        assert_eq!(soundex(""), "");
        assert_eq!(soundex("12345-!@#"), "");
        assert_eq!(soundex("A"), "A000");
        assert_eq!(compute_soundex("Main"), "M500");
    }

    #[test]
    fn test_damerau_levenshtein_address_tokens() {
        assert_eq!(damerau_levenshtein("STREET", "STREET"), 0);
        assert_eq!(damerau_levenshtein("STREET", "STERET"), 1);
        assert_eq!(damerau_levenshtein("AVENUE", "AVNEUE"), 1);
        assert_eq!(damerau_levenshtein("BOULEVARD", "BLVD"), 5);
    }

    #[test]
    fn test_damerau_levenshtein_edge_cases() {
        assert_eq!(damerau_levenshtein("", ""), 0);
        assert_eq!(damerau_levenshtein("ABC", ""), 3);
        assert_eq!(damerau_levenshtein("", "ABC"), 3);
        assert_eq!(damerau_levenshtein("CA", "AC"), 1);
        assert_eq!(damerau_levenshtein("ABC", "CA"), 2);
    }

    #[test]
    fn test_normalize_company_tokens_rs() {
        let (t1, amp1, init1) = normalize_company_tokens_rs("The I. B. M. Corporation");
        assert_eq!(t1, vec!["THE", "IBM", "CORPORATION"]);
        assert!(!amp1);
        assert!(init1);

        let (t2, amp2, init2) = normalize_company_tokens_rs("I B M Holdings & Group L.L.C");
        assert_eq!(t2, vec!["IBM", "HOLDINGS", "AND", "GROUP", "LLC"]);
        assert!(amp2);
        assert!(init2);

        let (t3, amp3, init3) = normalize_company_tokens_rs("Novo Nordisk A/S");
        assert_eq!(t3, vec!["NOVO", "NORDISK", "AS"]);
        assert!(!amp3);
        assert!(!init3);

        let (t3b, amp3b, init3b) = normalize_company_tokens_rs("U.S. A/S");
        assert_eq!(t3b, vec!["US", "AS"]);
        assert!(!amp3b);
        assert!(init3b);

        let (t4, amp4, init4) = normalize_company_tokens_rs("Booking.com B.V");
        assert_eq!(t4, vec!["BOOKING", "COM", "BV"]);
        assert!(!amp4);
        assert!(init4);

        let (t5, _, _) = normalize_company_tokens_rs("ज़ी एंटरटेनमेंट");
        assert_eq!(t5, vec!["ज़ी", "एंटरटेनमेंट"]);

        let (t6, _, _) = normalize_company_tokens_rs("บ.จ.ก. สยามพาณิชย์");
        assert_eq!(t6, vec!["บ", "จ", "ก", "สยามพาณิชย์"]);

        let batch = normalize_batch_company_tokens_rs(vec![
            "Beta S.A. de C.V.".to_string(),
            "Smith + Associates".to_string(),
            "KKR Opportunities III S.à r.l.".to_string(),
            "Société Générale S.A.".to_string(),
        ]);
        assert_eq!(batch.len(), 4);
        assert_eq!(batch[0].0, vec!["BETA", "SA", "DE", "CV"]);
        assert_eq!(batch[1].0, vec!["SMITH", "AND", "ASSOCIATES"]);
        assert!(batch[1].1);
        assert_eq!(batch[2].0, vec!["KKR", "OPPORTUNITIES", "III", "SA", "RL"]);
        assert!(batch[2].2);
        assert_eq!(batch[3].0, vec!["SOCIETE", "GENERALE", "SA"]);
    }

    #[test]
    fn test_fold_latin_diacritics_rs() {
        assert_eq!(fold_latin_diacritics_rs("Plain ASCII 123"), "Plain ASCII 123");
        assert_eq!(fold_latin_diacritics_rs("Đorđe & Łódź"), "Dorde & Lodz");
        assert_eq!(fold_latin_diacritics_rs("Ħal Qormi"), "Hal Qormi");
        assert_eq!(fold_latin_diacritics_rs("Mu\u{0308}nchen ß Æ Œ Þ"), "Munchen ss AE OE TH");
        assert_eq!(
            fold_latin_diacritics_rs("Brașov, Constanța — Hồ Chí Minh — ḑ"),
            "Brasov, Constanta — Ho Chi Minh — d"
        );
        assert_eq!(
            fold_latin_diacritics_rs("Ǿ ǿ Ǽ ǽ Ĳ ĳ Ǉ ǉ Ǌ ǌ Ǆ ǆ"),
            "O o AE ae IJ ij LJ lj NJ nj DZ dz"
        );
    }

    #[test]
    fn test_resolve_country_or_cc_and_batch_rs() {
        assert_eq!(resolve_country_or_cc_rs("BD"), Some("880"));
        assert_eq!(resolve_country_or_cc_rs("CR"), Some("506"));
        assert_eq!(resolve_country_or_cc_rs("IS"), Some("354"));
        assert_eq!(resolve_country_or_cc_rs("SK"), Some("421"));
        assert_eq!(resolve_country_or_cc_rs("BGD"), Some("880"));
        assert_eq!(resolve_country_or_cc_rs("356"), Some("356"));
        assert_eq!(resolve_country_or_cc_rs("+44"), Some("44"));
        assert_eq!(resolve_country_or_cc_rs("UK"), Some("44"));
        assert_eq!(resolve_country_or_cc_rs(""), None);
        assert_eq!(resolve_country_or_cc_rs("+US"), None);
        assert_eq!(resolve_country_or_cc_rs("XX"), None);

        let batch = standardize_batch_with_country_rs(
            vec![
                "8171234567".to_string(),
                "8171234567".to_string(),
                "21234567".to_string(),
                "020 7946 0912".to_string(),
                "4155552671".to_string(),
                "4155552671".to_string(),
                "4155552671".to_string(),
            ],
            vec![
                "BD".to_string(),
                "BGD".to_string(),
                "356".to_string(),
                "+44".to_string(),
                "".to_string(),
                "XX".to_string(),
            ],
            "1",
        );
        assert_eq!(
            batch,
            vec![
                Some("+8808171234567".to_string()),
                Some("+8808171234567".to_string()),
                Some("+35621234567".to_string()),
                Some("+442079460912".to_string()),
                Some("+14155552671".to_string()),
                None,
                Some("+14155552671".to_string()),
            ]
        );

        assert_eq!(
            standardize_batch_e164_rs(vec!["4155552671".to_string()], "XX"),
            vec![None]
        );
        assert_eq!(
            standardize_batch_e164_rs(vec!["020 7946 0912".to_string()], "+44"),
            vec![Some("+442079460912".to_string())]
        );
        assert_eq!(
            standardize_batch_with_country_rs(vec!["4155552671".to_string()], vec!["".to_string()], "XX"),
            vec![None]
        );
    }

    #[test]
    fn test_batch_e164_lexical_and_trunk_parity_rs() {
        assert_eq!(
            standardize_batch_e164_rs(
                vec![
                    "+33 1 42 68 53 00 poste 104".to_string(),
                    "+49 30 123456 Durchwahl 42".to_string(),
                    "+1 415-555-2671 (x104)".to_string(),
                    "415-555-2671 p104".to_string(),
                    "415-555-2671/x104".to_string(),
                    "415-555-2671#104".to_string(),
                    "415-555-2671 (office)".to_string(),
                    "+1-415-555-2671 24hrs".to_string(),
                    "+1-415-555-2671 (24 hours)".to_string(),
                    "415-555-2671 24/7".to_string(),
                    "855-508-401k-2".to_string(),
                    "1-800-AB-C".to_string(),
                    "Desk #2: 415-555-2671".to_string(),
                    "Office 2 - 415-555-2671".to_string(),
                    "\u{200b}415-555-2671".to_string(),
                    "8:00 AM".to_string(),
                ],
                "1"
            ),
            vec![
                Some("+33142685300".to_string()),
                Some("+4930123456".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                None,
                None,
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                Some("+14155552671".to_string()),
                None,
            ]
        );
        assert_eq!(
            standardize_batch_e164_rs(vec!["02 1234 5678".to_string()], "39"),
            vec![Some("+390212345678".to_string())]
        );
        assert_eq!(
            standardize_batch_e164_rs(vec!["01 42 68 53 00".to_string()], "33"),
            vec![Some("+33142685300".to_string())]
        );
        assert_eq!(
            standardize_batch_e164_rs(vec!["6123 4567 Office".to_string()], "61"),
            vec![Some("+6161234567".to_string())]
        );
        let mb_res = standardize_batch_e164_rs(
            vec!["123²4567890".to_string(), "tel:+12025550101".to_string()],
            "1",
        );
        assert_eq!(mb_res.len(), 2);
        assert_eq!(mb_res[1], Some("+12025550101".to_string()));
    }
}
