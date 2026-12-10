import pytest

import entity_standardizer
from entity_standardizer.address import (
    SpatialEngine,
    SpatialResolutionResult,
    get_default_spatial_engine,
    lat_lng_to_h3,
    resolve_spatial_coordinates,
)
from entity_standardizer.address.international.diacritics import (
    LIGATURE_MAP,
    fold_to_ascii_key,
)
from entity_standardizer.batch import (
    _FORMULA_PREFIXES,
    _csv_safe_cell,
    buffered_chunk_generator,
    chunk_generator,
)
from entity_standardizer.cache import clear_cache, get_cache_stats
from entity_standardizer.normalization import (
    LATIN_LIGATURE_AND_STROKE_MAP,
    fold_latin_diacritics,
)


def test_batch_formula_injection_and_chunking() -> None:
    # Test formula prefix escaping
    for prefix in _FORMULA_PREFIXES:
        injected = f"{prefix}SUM(1+1)"
        safe = _csv_safe_cell(injected)
        assert safe == f"'{prefix}SUM(1+1)"

    # Non-formula strings and non-string types
    assert _csv_safe_cell(" =CMD|'/C calc'!A0") == "' =CMD|'/C calc'!A0"
    assert _csv_safe_cell("\n=1+1") == "'\n=1+1"
    assert _csv_safe_cell("   ") == "   "
    assert _csv_safe_cell("Regular Text") == "Regular Text"
    assert _csv_safe_cell(12345) == 12345
    assert _csv_safe_cell(None) is None
    assert _csv_safe_cell(["nested"]) == ["nested"]

    # Invalid chunk_size
    with pytest.raises(ValueError, match="chunk_size must be at least 1"):
        list(buffered_chunk_generator(iter([{"a": 1}]), chunk_size=0))

    with pytest.raises(ValueError, match="chunk_size must be at least 1"):
        list(buffered_chunk_generator(iter([{"a": 1}]), chunk_size=-5))

    # Empty generator
    assert list(buffered_chunk_generator(iter([]), chunk_size=3)) == []
    assert list(chunk_generator(iter([]), chunk_size=3)) == []

    # Exact multiple of chunk_size
    items = [{"id": i} for i in range(6)]
    chunks = list(buffered_chunk_generator(iter(items), chunk_size=3))
    assert len(chunks) == 2
    assert len(chunks[0]) == 3 and chunks[0][0]["id"] == 0
    assert len(chunks[1]) == 3 and chunks[1][2]["id"] == 5

    # Remainder chunk
    items_odd = [{"id": i} for i in range(5)]
    chunks_odd = list(chunk_generator(iter(items_odd), chunk_size=2))
    assert len(chunks_odd) == 3
    assert len(chunks_odd[0]) == 2
    assert len(chunks_odd[1]) == 2
    assert len(chunks_odd[2]) == 1 and chunks_odd[2][0]["id"] == 4


def test_diacritic_parity_and_canonical_maps() -> None:
    # Check canonical table completeness
    assert "đ" in LATIN_LIGATURE_AND_STROKE_MAP
    assert "Đ" in LATIN_LIGATURE_AND_STROKE_MAP
    assert "ħ" in LATIN_LIGATURE_AND_STROKE_MAP
    assert "Ħ" in LATIN_LIGATURE_AND_STROKE_MAP
    assert LATIN_LIGATURE_AND_STROKE_MAP["đ"] == "d"
    assert LATIN_LIGATURE_AND_STROKE_MAP["Đ"] == "D"
    assert LATIN_LIGATURE_AND_STROKE_MAP["ħ"] == "h"
    assert LATIN_LIGATURE_AND_STROKE_MAP["Ħ"] == "H"

    # LIGATURE_MAP derived upper-case
    assert LIGATURE_MAP["đ"] == "D"
    assert LIGATURE_MAP["Đ"] == "D"
    assert LIGATURE_MAP["ħ"] == "H"
    assert LIGATURE_MAP["Ħ"] == "H"

    # Diacritic folding tests
    assert fold_latin_diacritics("đ") == "d"
    assert fold_latin_diacritics("Đ") == "D"
    assert fold_latin_diacritics("ħ") == "h"
    assert fold_latin_diacritics("Ħ") == "H"
    assert fold_latin_diacritics("Đorđe") == "Dorde"
    assert fold_latin_diacritics("Għasri") == "Ghasri"
    assert fold_latin_diacritics("Māra") == "Mara"
    assert fold_latin_diacritics("Kraków") == "Krakow"

    # ASCII key folding parity
    assert fold_to_ascii_key("Đorđe") == "DORDE"
    assert fold_to_ascii_key("Għasri") == "GHASRI"


def test_diacritic_non_latin_and_symbol_preservation_parity() -> None:
    """Assert non-Latin scripts and symbols are preserved without mutation across Python and Rust."""
    from entity_standardizer._native_dispatch import _native_mod, is_native_available
    from entity_standardizer.normalization import (
        _fold_latin_diacritics_py,
        fold_latin_diacritics,
    )

    test_cases: list[tuple[str, str]] = [
        # 1. ASCII fast-path verification (exercises isascii() == True)
        ("Acme Corp 123 Main St.", "Acme Corp 123 Main St."),
        ("Plain ASCII String without any accents!", "Plain ASCII String without any accents!"),
        # 2. Cyrillic: Ukrainian, Russian, Belarusian, Kazakh (preserving precomposed ї, etc.)
        ("Київ, Одеса, Львів, Харків", "Київ, Одеса, Львів, Харків"),
        ("Москва, Санкт-Петербург, Минск, Алматы", "Москва, Санкт-Петербург, Минск, Алматы"),
        # 3. Greek: Monotonic & polytonic accented vowels (preserving ή, ί, ό, ά, etc.)
        ("Αθήνα, Θεσσαλονίκη, Πάτρα, Ηράκλειο, Λάρισα", "Αθήνα, Θεσσαλονίκη, Πάτρα, Ηράκλειο, Λάρισα"),
        ("ά έ ή ί ό ύ ώ ΐ ΰ", "ά έ ή ί ό ύ ώ ΐ ΰ"),
        # 4. Arabic: Mashriq and Gulf (preserving hamza أ, ta marbuta ة, and harakat)
        ("دبي, أبوظبي, الرياض, القاهرة, بيروت", "دبي, أبوظبي, الرياض, القاهرة, بيروت"),
        ("عَمَّان, مَسْقَط", "عَمَّان, مَسْقَط"),
        # 5. Korean Hangul: Precomposed NFC syllables must NOT decompose to individual Jamo
        ("서울특별시 강남구 테헤란로 152", "서울특별시 강남구 테헤란로 152"),
        ("부산광역시 해운대구, 제주특별자치도", "부산광역시 해운대구, 제주특별자치도"),
        # 6. Chinese & Japanese: CJK ideographs, Hiragana, Katakana
        ("北京市 海淀区, 广州市 天河区, 香港特別行政區", "北京市 海淀区, 广州市 天河区, 香港特別行政區"),
        ("東京都 新宿区, とうきょう, トウキョウ", "東京都 新宿区, とうきょう, トウキョウ"),
        # 7. Thai: Consonants, vowels, and tone marks
        ("กรุงเทพมหานคร, เชียงใหม่, ภูเก็ต, พัทยา", "กรุงเทพมหานคร, เชียงใหม่, ภูเก็ต, พัทยา"),
        # 8. Devanagari & Kannada: Indic scripts with matras and halant
        ("नई दिल्ली, मुम्बई, ಬೆಂಗಳೂರು, சென்னை", "नई दिल्ली, मुम्बई, ಬೆಂಗಳೂರು, சென்னை"),
        # 9. Symbols & Emojis: Compatibility symbols (™ must NOT become TM), legal, and emojis
        (
            "🏢 Company HQ 🚀 Acme Corp 🌐 123 Main St. © 2026 ® ™ ℠ № § ¶ °",
            "🏢 Company HQ 🚀 Acme Corp 🌐 123 Main St. © 2026 ® ™ ℠ № § ¶ °",
        ),
        # 10. Mixed Latin diacritics and non-Latin scripts (only Latin diacritics fold!)
        ("Acme™ Corporation, Київ (Kyiv), Ukraine - Crème Brûlée HQ", "Acme™ Corporation, Київ (Kyiv), Ukraine - Creme Brulee HQ"),
        ("Hôtel de Ville, Αθήνα 105 52, Greece", "Hotel de Ville, Αθήνα 105 52, Greece"),
        ("Branch: 서울특별시 강남구 & أبوظبي Tower #100", "Branch: 서울특별시 강남구 & أبوظبي Tower #100"),
    ]

    for raw, expected in test_cases:
        # Verify pure Python implementation
        py_folded = _fold_latin_diacritics_py(raw)
        assert py_folded == expected, f"Pure-Python mismatch for {raw!r}: got {py_folded!r}, expected {expected!r}"

        # Verify active dispatch function
        dispatch_folded = fold_latin_diacritics(raw)
        assert dispatch_folded == expected, f"Dispatch mismatch for {raw!r}: got {dispatch_folded!r}, expected {expected!r}"

        # If native extension is compiled and available, verify 100% Rust equality
        if is_native_available() and hasattr(_native_mod, "fold_latin_diacritics_rs"):
            rust_folded = _native_mod.fold_latin_diacritics_rs(raw)
            assert rust_folded == expected, f"Rust mismatch for {raw!r}: got {rust_folded!r}, expected {expected!r}"
            assert rust_folded == py_folded, f"Rust vs Python parity failure for {raw!r}"


def test_lazy_spatial_exports_and_dir() -> None:
    import entity_standardizer.address as addr_mod

    # Dir check includes PEP 562 lazy exports
    dir_symbols = dir(addr_mod)
    assert "lat_lng_to_h3" in dir_symbols
    assert "SpatialEngine" in dir_symbols
    assert "SpatialResolutionResult" in dir_symbols
    assert "resolve_spatial_coordinates" in dir_symbols
    assert "get_default_spatial_engine" in dir_symbols

    # Access lazy symbols
    assert entity_standardizer.__version__ == "2.1.0"
    assert lat_lng_to_h3(37.7749, -122.4194) == "8a283082800ffff"
    engine = get_default_spatial_engine()
    assert isinstance(engine, SpatialEngine)
    assert callable(resolve_spatial_coordinates)

    # Resolution result class
    res = SpatialResolutionResult(
        latitude=37.7749,
        longitude=-122.4194,
        precision="CONFIRMED_ROOFTOP",
        accuracy_radius_meters=15.0,
        stage=1,
        source="TEST",
        h3_res10="8a283082800ffff",
    )
    assert res.h3_res10 == "8a283082800ffff"
    assert res.as_dict()["h3_res10"] == "8a283082800ffff"

    # AttributeError on invalid attribute
    with pytest.raises(AttributeError, match="has no attribute 'non_existent_export'"):
        getattr(addr_mod, "non_existent_export")


def test_cache_unification_stats_and_clearing() -> None:
    # Clear cache and verify structure
    clear_cache()
    stats = get_cache_stats()
    assert "l1" in stats
    assert "l2_enabled" in stats
    assert "l2_hits" in stats
    assert "l2_misses" in stats
    assert "phone" in stats
    assert "address" in stats

    # Address cache uninitialized / None branch
    from entity_standardizer.address import cache as _addr_cache

    saved_addr_cache = _addr_cache._DEFAULT_CACHE
    try:
        _addr_cache._DEFAULT_CACHE = None
        stats_no_addr = get_cache_stats()
        assert stats_no_addr["address"]["enabled"] is True
        assert stats_no_addr["address"]["l1"]["size"] == 0
        clear_cache()

        # Initialize address cache and test populated stats
        _addr_cache.get_default_cache()
        stats_with_addr = get_cache_stats()
        assert stats_with_addr["address"]["enabled"] is True
        clear_cache()
    finally:
        _addr_cache._DEFAULT_CACHE = saved_addr_cache
