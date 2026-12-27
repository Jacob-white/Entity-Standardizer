"""Targeted regression tests for the comprehensive codebase audit fixes and 100% coverage gates."""

from __future__ import annotations

import csv
import sys
import types
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from fastapi.testclient import TestClient

from entity_standardizer import (
    _native_dispatch,
    arrow as arrow_mod,
    cli,
    cluster_contact_records,
    compare_contacts,
    deduplicate_companies,
    deduplicate_persons,
    standardize_contact,
    standardize_social,
    standardize_url,
)
from entity_standardizer.address import (
    _native_dispatch as addr_native_dispatch,
    batch as addr_batch,
    fuzzy as addr_fuzzy,
    standardize_address,
)
from entity_standardizer.address.autocomplete import AutocompleteEngine
from entity_standardizer.address.care_of import _street_after_legal_suffix
from entity_standardizer.address.delivery import evaluate_delivery_intelligence
from entity_standardizer.address.international.base import CountryGrammarRegistry
from entity_standardizer.address.normalization import _has_uk_postcode
from entity_standardizer.address.registry import lookup_corporate_registry
from entity_standardizer.address.spatial.engine import SpatialEngine
from entity_standardizer.address.spatial.ingestion import (
    OpenAddressesIngestor,
    OsmBuildingIngestor,
)
from entity_standardizer.address.us_street_parser import _rule_based_us_street_parse
from entity_standardizer.company import StandardizedCompany, is_generic_brand_stem
from entity_standardizer.group import _strip_rep_code_prefix, score_member_rosters
from entity_standardizer.identifiers import compare_external_ids, standardize_external_id
from entity_standardizer.matcher import BlockingRule, CrossSystemMatcher, _coerce_roster_arg
from entity_standardizer.mcp.server import handle_mcp_request
from entity_standardizer.person import StandardizedPerson, resolve_given_name_roots
from entity_standardizer import person as person_mod
from entity_standardizer.scoring import (
    FellegiSunterModel,
    SignalEvidence,
    TermFrequencyStats,
    explain_and_score_entities,
)
from entity_standardizer.server import create_app, max_json_bytes
from entity_standardizer.workbench import io_formats, match_runner as mr
from entity_standardizer.workbench.mapping import ColumnMapping, MappingConfig
from entity_standardizer.workbench.options import StandardizationOptions
from entity_standardizer.workbench.standardize_runner import standardize_row_with_config


def test_native_dispatch_batch_country_cache_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_ok(raws: list[str], ccs: list[str], default_cc: str) -> list[str]:
        calls.append(list(ccs))
        return [f"+{cc}{r}" for r, cc in zip(raws, ccs)]

    fake_mod = types.SimpleNamespace(standardize_batch_with_country_rs=fake_ok)
    monkeypatch.setattr(_native_dispatch, "_native_mod", fake_mod)
    out = _native_dispatch.standardize_batch_with_country_dispatch(
        [("2025550101", "US"), ("2025550102", "US")]
    )
    assert out == ["+12025550101", "+12025550102"]
    assert calls == [["1", "1"]]

    def fake_boom(*_args: Any) -> list[str]:
        raise UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogate")

    monkeypatch.setattr(
        _native_dispatch,
        "_native_mod",
        types.SimpleNamespace(standardize_batch_with_country_rs=fake_boom),
    )
    fallback = _native_dispatch.standardize_batch_with_country_dispatch([("2025550103", "US")])
    assert fallback == ["+12025550103"]


def test_arrow_scalar_coercion_and_polars_options() -> None:
    assert arrow_mod._coerce_arrow_scalar(None) is None
    assert arrow_mod._coerce_arrow_scalar(True) is None
    assert arrow_mod._coerce_arrow_scalar(float("nan")) is None
    assert arrow_mod._coerce_arrow_scalar(float("inf")) is None
    assert arrow_mod._coerce_arrow_scalar(10001.0) == "10001"
    assert arrow_mod._coerce_arrow_scalar(12.5) == "12.5"
    assert arrow_mod._coerce_arrow_scalar(1e16) == str(1e16)

    df_phone = pl.DataFrame({"phone": ["202-555-0101"]})
    res_p = arrow_mod.standardize_polars(df_phone, "phone", as_struct=True, include_matching_keys=True)
    assert res_p.height == 1

    df_addr = pl.DataFrame({"street1": ["350 5th Ave, New York, NY 10118"]})
    res_a = arrow_mod.standardize_addresses_polars(df_addr, "street1", as_struct=True, include_matching_keys=True)
    assert res_a.height == 1

    df_co = pl.DataFrame({"company": ["Acme Holdings LLC"]})
    assert arrow_mod.standardize_companies_polars(df_co, "company", as_struct=True, include_matching_keys=True).height == 1

    df_pe = pl.DataFrame({"person": ["Dr. Bob Smith"]})
    assert arrow_mod.standardize_persons_polars(df_pe, "person", as_struct=True, include_matching_keys=True).height == 1

    df_em = pl.DataFrame({"email": ["alice@acme.example"]})
    assert arrow_mod.standardize_emails_polars(df_em, "email", as_struct=True).height == 1

    df_url = pl.DataFrame({"url": ["https://www.acme.example"]})
    assert arrow_mod.standardize_urls_polars(df_url, "url", as_struct=True).height == 1

    df_soc = pl.DataFrame({"social": ["@acme_demo"]})
    assert arrow_mod.standardize_socials_polars(df_soc, "social", as_struct=True).height == 1

    df_ct = pl.DataFrame(
        {
            "street1": ["350 5th Ave"],
            "suite": ["Ste 100"],
            "city": ["New York"],
            "state": ["NY"],
            "postal_code": ["10118"],
            "phone": ["212-555-0101"],
            "fax_num": ["212-555-0102"],
            "role": ["CCO"],
            "soc": ["https://x.com/acme_demo"],
        }
    )
    res_ct = arrow_mod.standardize_contacts_polars(
        df_ct,
        as_struct=True,
        street2_col="suite",
        fax_col="fax_num",
        job_title_col="role",
        social_col="soc",
    )
    assert res_ct.height == 1


def test_cli_ui_hosts_cluster_and_batch_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launched: list[dict[str, Any]] = []
    fake_uvicorn = types.SimpleNamespace(run=lambda *args, **kwargs: launched.append(kwargs))
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setitem(sys.modules, "fastapi", types.SimpleNamespace())

    assert cli.main(["ui", "--host", "localhost", "--port", "8124"]) == 0
    assert cli.main(["ui", "--host", "my-custom-host.example", "--port", "8125"]) == 0
    assert len(launched) == 2

    assert cli.main(["cluster-contacts", "[123]"]) == 1
    assert cli.main(["cluster-contacts", "{bad json"]) == 1
    assert cli.main(["batch", str(tmp_path / "missing.csv"), str(tmp_path / "out.csv")]) == 1


def test_company_helpers_and_dedup_lineage_branches() -> None:
    assert is_generic_brand_stem(None) is True
    assert is_generic_brand_stem("   ") is True
    assert is_generic_brand_stem("HOLDINGS GROUP") is True

    empty_co = StandardizedCompany(raw_input="X", base_name=None, legal_name=None, is_valid=True)
    clusters = deduplicate_companies(
        ["Osaic Wealth Inc", "Securities America Advisors Inc", empty_co]
    )
    assert len(clusters) >= 2


def test_dedup_shared_phone_conflict_and_address_conflict() -> None:
    clusters = cluster_contact_records(
        [
            {"id": "1", "person_name": "Alice Smith", "phone": "+18005550100"},
            {"id": "2", "person_name": "Bob Jones", "phone": "+18005550101"},
        ],
        fuzzy_threshold=0.80,
    )
    assert len(clusters) == 2

    addr_clusters = cluster_contact_records(
        [
            {"id": "a", "person_name": "John Smith Jr", "street1": "100 Oak St", "city": "Austin", "state": "TX", "postal_code": "78701"},
            {"id": "b", "person_name": "John Smith Sr", "street1": "100 Oak St", "city": "Austin", "state": "TX", "postal_code": "78701"},
            {"id": "c", "person_name": "John Smith Sr", "street1": "100 Oak St", "city": "Austin", "state": "TX", "postal_code": "78701"},
        ]
    )
    assert len(addr_clusters) == 2


def test_group_identifiers_joint_person_web_scoring_mcp_server() -> None:
    # group.py
    assert _strip_rep_code_prefix("ABC - Wealth Partners") == ("ABC - Wealth Partners", False)
    assert score_member_rosters(None, "ALICE|BOB").jaccard == 0.0
    assert score_member_rosters(b"ALICE;BOB", "ALICE").shared_count == 1

    # identifiers.py
    assert not standardize_external_id(True).is_valid
    assert standardize_external_id("1234567890123456.0").is_corrupted_float
    id_cmp = compare_external_ids(
        standardize_external_id("12345", id_type="CRD"),
        standardize_external_id("12345", id_type="LEI"),
    )
    assert id_cmp.match_type == "ID_TYPE_MISMATCH"

    # joint.py
    c_paren = standardize_contact(street1="100 Main St (https://portal.example)")
    assert c_paren.website is not None and c_paren.website.is_valid
    c_conflict = compare_contacts(
        {"person_name": "Alice Smith", "organization": "Acme Widgets LLC", "phone": "202-555-0144"},
        {"person_name": "Robert Jones", "organization": "Acme Widgets LLC", "phone": "202-555-0144"},
    )
    assert c_conflict.match_type == "PERSON_CONFLICT"

    # person.py
    orig_multi = dict(person_mod._MULTI_ROOT_DIMINUTIVES)
    orig_multi["TESTDIM"] = ("BOB",)
    person_mod._MULTI_ROOT_DIMINUTIVES = orig_multi
    try:
        roots = resolve_given_name_roots("TESTDIM")
        assert "BOB" in roots and "ROBERT" in roots
    finally:
        orig_multi.pop("TESTDIM", None)
        person_mod._MULTI_ROOT_DIMINUTIVES = orig_multi

    mono = StandardizedPerson(
        raw_input="Prince",
        full_name="PRINCE",
        last_name="PRINCE",
        person_key="PRINCE|||",
        person_root_key="PRINCE|",
        is_valid=True,
    )
    assert len(deduplicate_persons([mono])) == 1

    # web.py
    long_host = "https://" + ("a" * 60 + ".") * 5 + "example"
    assert not standardize_url(long_host).is_valid
    assert not standardize_social("@___", platform="X").is_valid
    assert not standardize_social("@UNKNOWN", platform="X").is_valid
    assert not standardize_social("twitter: bad handle").is_valid

    # scoring.py
    ev_zero = SignalEvidence("WEAK", 0.0, "zero weight", is_conflict=False)
    fs = FellegiSunterModel.fit_em([[ev_zero]], min_pairs=1)
    assert fs is not None
    alias_res = explain_and_score_entities(
        {"address": "100 Main St", "organization": "Acme Corp", "person_name": "Jane Doe", "ignored_extra": "x"},
        {"address": "100 Main St", "organization": "Acme Corp", "person_name": "Jane Doe"},
    )
    assert alias_res.score > 0.65
    ca = standardize_contact(street1="100 Main St Ste 100", city="Austin", state="TX", postal_code="78701")
    cb = standardize_contact(street1="100 Main St Ste 200", city="Austin", state="TX", postal_code="78701")
    stats = TermFrequencyStats.from_contacts([ca, cb])
    bldg_res = explain_and_score_entities(ca, cb, frequency_stats=stats)
    assert bldg_res.evidence
    uk_a = standardize_contact(street1="10 Downing St", city="London", postal_code="SW1A 2AA", country="GB")
    uk_b = standardize_contact(street1="12 Downing St", city="London", postal_code="SW1A 2AA", country="GB")
    assert explain_and_score_entities(uk_a, uk_b).score >= 0.0

    # mcp/server.py
    mcp_err = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "lookup_country_dial_plan", "arguments": {"identifier": True}},
        }
    )
    assert mcp_err is not None and "error" in mcp_err


def test_server_max_json_bytes_and_413(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_JSON_MB", "not-a-float")
    assert max_json_bytes() == 32 * 1024 * 1024
    monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_JSON_MB", "-5")
    assert max_json_bytes() == 32 * 1024 * 1024
    monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_JSON_MB", "nan")
    assert max_json_bytes() == 32 * 1024 * 1024

    monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_JSON_MB", "0.0001")
    client = TestClient(create_app())
    resp = client.post("/v1/batch", json={"phones": ["202-555-0101"] * 20})
    assert resp.status_code == 413


def test_matcher_roster_evidence_potential_promotion_and_threshold() -> None:
    assert _coerce_roster_arg(b"ALICE|BOB") == ("ALICE", "BOB")
    assert _coerce_roster_arg("ALICE|BOB") == ("ALICE", "BOB")

    left = [
        {"id": "L0", "tag": "A", "members": "ZOE"},
        {"id": "L1", "tag": "A", "members": "ALICE;BOB"},
        {"id": "L2", "tag": "A", "members": "CAROL"},
    ]
    right = [
        {"id": "R0", "tag": "A", "members": "YAM"},
        {"id": "R1", "tag": "A", "members": "ALICE;DAVE"},
        {"id": "R2", "tag": "A", "members": "EVE"},
    ]
    rules = [
        BlockingRule(
            name="pot_low",
            key_fn=lambda r: r["tag"],
            pair_filter=lambda left_row, r: left_row["id"][1:] == r["id"][1:],
            evidence_fn=lambda _l, _r: [SignalEvidence("DIRECT_PHONE", 0.55, "low")],
        ),
        BlockingRule(
            name="pot_high_then_lower",
            key_fn=lambda r: r["tag"],
            pair_filter=lambda left_row, r: left_row["id"][1:] == r["id"][1:],
            evidence_fn=lambda left_row, _r: [SignalEvidence("DIRECT_PHONE", 0.62 if left_row["id"] == "L1" else 0.52, "mid")],
        ),
        BlockingRule(
            name="promote_middle",
            key_fn=lambda r: r["tag"],
            pair_filter=lambda left_row, r: left_row["id"] == "L1" and r["id"] == "R1",
            evidence_fn=lambda _l, _r: [SignalEvidence("DIRECT_PHONE", 0.90, "high")],
        ),
    ]
    matcher = CrossSystemMatcher(left, right)
    matched, potentials, _ = matcher.match(
        rules,
        match_threshold=0.75,
        potential_threshold=0.50,
        profile="CONTACT",
    )
    assert any(p.left_id == "L1" for p in matched)
    assert {p.left_id for p in potentials} == {"L0", "L2"}

    # Also exercise evidence_fn with fellegi_sunter scoring mode
    matcher.match(
        rules[:1],
        match_threshold=0.75,
        potential_threshold=0.50,
        profile="CONTACT",
        scoring_mode="fellegi_sunter",
    )

    # Set-jaccard roster rule below potential_threshold (line 583)
    roster_rule = BlockingRule(
        name="ros",
        mode="set_jaccard",
        roster_field="members",
        key_fn=lambda r: r["tag"],
        min_jaccard=0.1,
    )
    m2, p2, _ = matcher.match([roster_rule], match_threshold=0.98, potential_threshold=0.95)
    assert m2 == [] and p2 == []


def test_workbench_audit_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # io_formats.py
    empty_xlsx = tmp_path / "empty.xlsx"
    io_formats.write_xlsx_sheets(empty_xlsx, {})
    assert empty_xlsx.exists()
    dup_xlsx = tmp_path / "dup.xlsx"
    base = "A" * 35
    io_formats.write_xlsx_sheets(
        dup_xlsx,
        {base: (["c"], [{"c": "1"}]), base + "B": (["c"], [{"c": "2"}]), base + "C": (["c"], [{"c": "3"}])},
    )
    assert dup_xlsx.exists()

    # mapping.py
    with pytest.raises(ValueError, match="non-empty"):
        MappingConfig.from_dict({"mappings": [{"column": "  ", "role": "phone"}]})
    cfg = MappingConfig(mappings=[], group_cross_healing={"primary__2": False})
    assert cfg.is_cross_healing_enabled("primary__2") is False

    # options.py
    opts = StandardizationOptions.from_dict({"csv_formula_guard": True, "phone_format": "e164"})
    assert opts.csv_formula_guard is True
    assert StandardizationOptions.from_dict({"csv_formula_guard": "yes"}).csv_formula_guard is True
    assert StandardizationOptions.from_dict({"csv_formula_guard": "false"}).csv_formula_guard is False
    assert StandardizationOptions.from_dict({"csv_formula_guard": 1}).csv_formula_guard is True
    with pytest.raises(ValueError, match="Invalid boolean"):
        StandardizationOptions.from_dict({"csv_formula_guard": "maybe"})

    # standardize_runner.py
    row_cfg = MappingConfig(mappings=[ColumnMapping(column="note", role="organization")])
    out_rows, _ = standardize_row_with_config(
        {"note": "Acme Widgets LLC", "formula": "=SUM(1,2)"},
        row_cfg,
        StandardizationOptions(csv_formula_guard=True),
        is_delimited_export=True,
    )
    assert out_rows[0]["formula"].startswith("'")

    # match_runner.py validation
    with pytest.raises(ValueError, match="scoring_mode"):
        mr.MatchingOptions(scoring_mode="bad")
    with pytest.raises(ValueError, match="match_threshold"):
        mr.MatchingOptions(match_threshold=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="potential_threshold"):
        mr.MatchingOptions(potential_threshold=False)  # type: ignore[arg-type]
    parsed_opts = mr.MatchingOptions.from_dict({"switchboard_min_shared": None, "auto_standardize": "false"})
    assert parsed_opts.switchboard_min_shared == 4 and parsed_opts.auto_standardize is False

    # _blocking_keys_for_record partial branches (person_root_key=None, company_key=None, compact_company_key=None)
    minimal_contact = standardize_contact()
    minimal_contact.person = StandardizedPerson(raw_input="X", is_valid=True)
    minimal_contact.organization = StandardizedCompany(raw_input="Y", is_valid=True)
    minimal_rec = mr.PreparedEntityRecord(
        row_index=0,
        record_id="M1",
        raw_row={},
        external_id=None,
        crd=None,
        contact=minimal_contact,
        advisor_group=None,
        member_roster=set(),
        is_synthetic=False,
    )
    mr._blocking_keys_for_record(minimal_rec, frozenset({"person", "company"}), frozenset())

    # run_cross_system_match & run_single_file_dedup with fellegi_sunter + filtered signals + person CONFLICT
    left_csv = tmp_path / "l.csv"
    right_csv = tmp_path / "r.csv"
    headers = ["Company", "Person", "Phone", "Email"]
    l_rows = [
        ["Acme Widgets LLC", "Alice Smith", "202-555-0144", "alice@acme.example"],
        ["Beta Advisory LLC", "Carol White", "202-555-0145", "carol@beta.example"],
    ]
    r_rows = [
        ["Acme Widgets LLC", "Robert Jones", "202-555-0144", "robert@acme.example"],
        ["Beta Advisory LLC", "Carol White", "202-555-0145", "carol@beta.example"],
    ]
    for p, rows in ((left_csv, l_rows), (right_csv, r_rows)):
        with p.open("w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows([headers, *rows])
    map_cfg = MappingConfig(
        mappings=[
            ColumnMapping(column="Company", role="organization"),
            ColumnMapping(column="Person", role="person_name"),
            ColumnMapping(column="Phone", role="phone"),
            ColumnMapping(column="Email", role="email"),
        ]
    )
    fs_opts = mr.MatchingOptions(
        scoring_mode="fellegi_sunter",
        enabled_signals=("company", "person", "phone", "email"),
        potential_threshold=0.0,
    )
    m_session = mr.run_cross_system_match(left_csv, right_csv, map_cfg, map_cfg, fs_opts)
    assert any(p.field_comparisons.get("cmp_person") == "CONFLICT" for p in m_session.pairs)
    d_session = mr.run_single_file_dedup(left_csv, map_cfg, fs_opts)
    assert d_session.summary["cluster_count"] == 2

    # router.py invalid scoring_mode
    monkeypatch.setenv("ENTITY_STANDARDIZER_WORKBENCH_DIR", str(tmp_path / "wb"))
    client = TestClient(create_app())
    resp = client.post(
        "/ui/api/live/inspect",
        json={
            "mode": "compare",
            "scoring_mode": "invalid_mode",
            "entity_a": {"organization": "Acme"},
            "entity_b": {"organization": "Acme"},
        },
    )
    assert resp.status_code in (400, 422)


def test_address_subsystem_audit_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    # batch.py 11-tuple worker call + ContextVar reset
    res_rows, _ = addr_batch._worker_process_chunk(
        (
            [{"street1": "350 5th Ave", "street2": "", "city": "New York", "state": "NY", "postal_code": "10118", "country": "US"}],
            "street1",
            "street2",
            "city",
            "state",
            "postal_code",
            "country",
            False,
            False,
            None,
            True,
        )
    )
    assert len(res_rows) == 1

    # care_of.py line 106
    assert _street_after_legal_suffix("ACME CORP, DEPT 100, 200 MAIN ST") != ""

    # delivery.py line 162
    deliv = evaluate_delivery_intelligence(
        street1="350 5th Ave",
        city="New York",
        state="NY",
        postal_code="10118",
        address_status="parse_failed",
    )
    assert deliv is not None

    # fast_path.py lines 370-371 (9-digit unhyphenated ZIP)
    fp = standardize_address(street1="100 Main St", city="Boston", state="MA", postal_code="021081234", country="US")
    assert fp.postal_code == "02108-1234"

    # fuzzy.py line 44 (native path hit even under force-pure startup)
    monkeypatch.setattr(addr_native_dispatch, "_NATIVE_MODULE", types.SimpleNamespace(damerau_levenshtein_distance=lambda _a, _b: 1))
    monkeypatch.setattr(addr_native_dispatch, "_NATIVE_AVAILABLE", True)
    monkeypatch.setattr(addr_native_dispatch, "_FORCE_PURE_PYTHON", False)
    assert addr_fuzzy.damerau_levenshtein_distance("MAIN", "MIAN") == 1

    # international/australia.py line 291
    au = standardize_address(street1="2000 George St", city="Sydney", state="NSW", postal_code="", country="AU")
    assert au.postal_code == ""

    # international/base.py line 943
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St, SE, Anytown") == "USA"

    # international/singapore.py line 141
    from entity_standardizer.address.international.singapore import SingaporeGrammar

    sg_parsed = SingaporeGrammar().parse([], {"street1": "PO BOX  048616, 1 RAFFLES PLACE 048615"})
    assert sg_parsed.postal_code == "048615"

    # normalization.py lines 119-121
    assert _has_uk_postcode("SW1 1ST AVE") is False

    # registry.py lines 194-195, 202-203, 236-237
    assert lookup_corporate_registry("300 Delaware Ave", city="Wilmington", state="DE", postal_code="19801") is not None
    assert lookup_corporate_registry("80 State St", city="Albany", state="NY", postal_code="12207") is not None
    assert lookup_corporate_registry("300 Delaware Ave", city="Wilmington", state="DE", postal_code="999") is None

    # spatial/engine.py & ingestion.py
    engine = SpatialEngine(seed=False)
    try:
        pid = engine.insert_point("K1", "B1", 40.7, -74.0, street_number=-1)
        assert pid > 0
        with pytest.raises(ValueError, match="segment coordinates"):
            engine.insert_street_segment("MAIN ST", 1, 10, 95.0, -74.0, 40.7, -74.0)
        with pytest.raises(ValueError, match="invalid coordinates"):
            engine.insert_postal_centroid("10001", 95.0, 0.0)
        with pytest.raises(ValueError, match="radius_meters"):
            engine.query_radius(lon=-74.0, lat=40.7, radius_meters=-1.0)

        oa = OpenAddressesIngestor(engine)
        oa.ingest_records(
            [{"LAT": 40.71, "LON": -74.01, "NUMBER": "99999999999999999999", "STREET": "OAK ST", "CITY": "NEW YORK", "REGION": "NY", "POSTCODE": "10001"}]
        )
        osm = OsmBuildingIngestor(engine)
        osm.ingest_features(
            [
                {
                    "geometry": {"type": "Point", "coordinates": [-74.02, 40.72]},
                    "properties": {"addr:housenumber": "99999999999999999999", "addr:street": "ELM ST", "addr:city": "NEW YORK", "addr:state": "NY", "addr:postcode": "10001"},
                }
            ]
        )
    finally:
        engine.close()

    # us_street_parser.py lines 227, 246-249
    st1, _, ok = _rule_based_us_street_parse("100 N EAST ST")
    assert ok and st1 == "100 N EAST ST"

    # sanity: AutocompleteEngine still works without dead empty-token guard
    ac = AutocompleteEngine()
    ac.index_address("350 5th Ave", "New York", "NY", "10118")
    assert ac.search("350 5th")
