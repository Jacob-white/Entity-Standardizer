"""Regression tests for the repo-audit fixes: bucket caps, eviction safety, host guard, upload limit, xlsx text cells."""

from __future__ import annotations

import csv
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from entity_standardizer.dedup import iter_bucket_pairs
from entity_standardizer.server import create_app
from entity_standardizer.workbench import io_formats
from entity_standardizer.workbench import match_runner as mr
from entity_standardizer.workbench.io_formats import FileFormatSpec, write_tabular_output, write_xlsx_sheets
from entity_standardizer.workbench.mapping import auto_detect_mappings
from entity_standardizer.workbench.router import WorkbenchWorkspace

REPO = Path(__file__).resolve().parent.parent
COLS = ["Company", "Street", "City", "State", "Zip"]


def _csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([COLS, *rows])
    return path


def _mapping(rows: list[list[str]]):
    return auto_detect_mappings(COLS, [dict(zip(COLS, r)) for r in rows])


def test_iter_bucket_pairs_yields_each_pair_once() -> None:
    assert list(iter_bucket_pairs([[0, 1, 2], [2, 1], [3]])) == [(0, 1), (0, 2), (1, 2)]


def test_oversized_buckets_are_skipped_and_counted(tmp_path: Path, monkeypatch) -> None:
    rows = [["Edward Jones", f"{i} Main St", f"Town{i}", "TX", f"7000{i}"] for i in range(4)]
    src = _csv(tmp_path / "f.csv", rows)
    mapping = _mapping(rows)

    assert mr.run_single_file_dedup(src, mapping, mr.MatchingOptions()).summary["skipped_oversized_buckets"] == 0

    monkeypatch.setattr(mr, "_MAX_BUCKET_SIZE", 2)
    dedup = mr.run_single_file_dedup(src, mapping, mr.MatchingOptions())
    assert dedup.summary["skipped_oversized_buckets"] >= 1
    assert dedup.summary["cluster_count"] == 4

    match = mr.run_cross_system_match(src, src, mapping, mapping, mr.MatchingOptions())
    assert match.scorecard["skipped_oversized_buckets"] >= 1
    # Only same-row links via unique address keys survive; the shared company bucket linked nothing across rows.
    assert match.pairs and all(p.left_idx == p.right_idx for p in match.pairs)


def test_query_pairs_pages_before_building_rows(tmp_path: Path) -> None:
    left = [
        ["Alpha Capital LLC", "1 Oak St", "Dallas", "TX", "75201"],
        ["Beta Wealth Inc", "2 Elm St", "Austin", "TX", "78701"],
        ["Zeta Holdings", "9 Pine St", "Reno", "NV", "89501"],
        ["Zulu Partners", "8 Fir St", "Reno", "NV", "89502"],
    ]
    right = left[:2]
    session = mr.run_cross_system_match(
        _csv(tmp_path / "l.csv", left),
        _csv(tmp_path / "r.csv", right),
        _mapping(left),
        _mapping(right),
        mr.MatchingOptions(),
    )
    page = session.query_pairs(view="all_pairs", offset=1, limit=1)
    assert page["total"] == len(session.pairs) >= 2 and len(page["items"]) == 1

    unmatched = session.query_pairs(view="unmatched_left", offset=1, limit=1)
    expected = len(session.left_records) - len(session.matched_left_set)
    assert unmatched["total"] == expected >= 2 and len(unmatched["items"]) == 1
    assert session.query_pairs(view="unmatched_left", search="zeta")["total"] == 1


def test_eviction_deletes_only_files_inside_workbench_root(tmp_path: Path) -> None:
    ws = WorkbenchWorkspace(root_dir=tmp_path / "wb", max_items=1)
    ws.jobs_dir.mkdir(parents=True)
    mine = tmp_path / "mine.csv"
    mine.write_text("a\n", encoding="utf-8")
    temp = ws.jobs_dir / "t.csv"
    temp.write_text("a\n", encoding="utf-8")
    spec = FileFormatSpec(format="csv")

    ws._put_bounded(ws.artifacts, "user", (mine, spec, "m.csv"), unlink_path=True)
    ws._put_bounded(ws.artifacts, "tmp", (temp, spec, "t.csv"), unlink_path=True)  # evicts the user's file entry
    assert mine.exists()
    ws._put_bounded(ws.artifacts, "next", (tmp_path / "gone.csv", spec, "n.csv"), unlink_path=True)  # evicts temp
    assert not temp.exists()


def test_sessions_use_a_smaller_cap_than_files(tmp_path: Path) -> None:
    ws = WorkbenchWorkspace(root_dir=tmp_path / "wb")
    assert ws.max_items == 48 and ws.max_sessions == 8
    for i in range(10):
        ws._put_bounded(ws.match_sessions, f"m{i}", object(), limit=ws.max_sessions)
    assert list(ws.match_sessions) == [f"m{i}" for i in range(2, 10)]


def test_host_guard_and_early_upload_limit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ENTITY_STANDARDIZER_WORKBENCH_DIR", str(tmp_path / "wb"))
    monkeypatch.delenv("ENTITY_STANDARDIZER_API_KEYS", raising=False)
    monkeypatch.setenv("ENTITY_STANDARDIZER_ALLOW_LOCAL_PATHS", "1")
    client = TestClient(create_app(), base_url="http://localhost")

    assert client.get("/ui").status_code == 200
    assert client.get("/ui", headers={"host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/ui", headers={"host": "[::1]:8000"}).status_code == 200
    assert client.get("/ui", headers={"host": "rebind.evil.example"}).status_code == 403
    monkeypatch.setenv("ENTITY_STANDARDIZER_ALLOW_LOCAL_PATHS", "0")
    assert client.get("/ui", headers={"host": "rebind.evil.example"}).status_code == 200

    monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_UPLOAD_MB", "0")
    big = b"a,b\n" + b"x,y\n" * 300_000
    assert client.post("/ui/api/upload", files={"file": ("big.csv", big)}).status_code == 413
    assert not (tmp_path / "wb" / "uploads").exists()  # refused before the handler ran


def test_xlsx_exports_keep_equals_cells_as_text(tmp_path: Path) -> None:
    spec = FileFormatSpec(format="xlsx")
    plain = tmp_path / "plain.xlsx"
    write_tabular_output(plain, ["a", "b"], [{"a": "=1+1", "b": "ok"}], spec)
    templ = tmp_path / "templ.xlsx"
    write_tabular_output(templ, ["a", "b"], [{"a": "=2+2", "b": "ok"}], spec, template_xlsx_path=plain)
    multi = tmp_path / "multi.xlsx"
    write_xlsx_sheets(multi, {"S": (["a"], iter([{"a": "=3+3"}]))})

    for path, text in ((plain, "=1+1"), (templ, "=2+2"), (multi, "=3+3")):
        wb = openpyxl.load_workbook(path)
        cell = wb.worksheets[0]["A2"]
        assert (cell.data_type, cell.value) == ("s", text)
        wb.close()


def test_xlsx_that_expands_too_far_is_rejected(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "small.xlsx"
    wb = openpyxl.Workbook()
    wb.save(path)
    monkeypatch.setattr(io_formats, "_MAX_XLSX_UNPACKED_BYTES", 1)
    with pytest.raises(ValueError, match="expand"):
        io_formats._open_xlsx_workbook(path, read_only=True)


def test_compose_file_is_loopback_only_and_requires_api_keys() -> None:
    compose = (REPO / "docker-compose.service.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:8000:8000"' in compose
    assert "ENTITY_STANDARDIZER_API_KEYS: ${ENTITY_STANDARDIZER_API_KEYS:?" in compose


# --- Wave 2 (P1) Security, ReDoS, XLSX, and Formula Guard Tests ---


def test_asgi_middleware_lifespan_submount_and_api_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify ASGI middleware handles non-HTTP scopes, sub-mounts, empty API_KEYS, and auth-before-limit."""
    import asyncio
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from entity_standardizer.server import app

    # 1. Non-HTTP (lifespan) scope passes directly through to inner ASGI app
    async def _exercise_lifespan() -> list[dict[str, object]]:
        sent: list[dict[str, object]] = []
        msgs = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])

        async def _recv() -> dict[str, object]:
            return next(msgs)

        async def _send(msg: dict[str, object]) -> None:
            sent.append(msg)

        await app({"type": "lifespan", "asgi": {"version": "3.0"}}, _recv, _send)
        return sent

    lifespan_events = asyncio.run(_exercise_lifespan())
    assert any(e.get("type") == "lifespan.startup.complete" for e in lifespan_events)

    # 2. Comma-only API_KEYS disables auth rather than locking out all callers
    monkeypatch.setenv("ENTITY_STANDARDIZER_API_KEYS", " , , ")
    client_open = TestClient(app)
    assert (
        client_open.post("/v1/standardize", json={"phone": "212-555-2368", "country": "US"}).status_code
        == 200
    )

    # 3. Sub-mount enforcement (/api/v1/standardize), public /health & /ready, and 401 before 413
    monkeypatch.setenv("ENTITY_STANDARDIZER_API_KEYS", "key-one, key-two")
    monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_UPLOAD_MB", "0.001")
    monkeypatch.setenv("ENTITY_STANDARDIZER_WORKBENCH_DIR", str(tmp_path / "wb"))

    parent = FastAPI()
    parent.mount("/api", app)
    sub_client = TestClient(parent)

    assert sub_client.get("/api/health").status_code == 200
    assert sub_client.get("/api/ready").status_code == 200
    assert (
        sub_client.post("/api/v1/standardize", json={"phone": "212-555-2368", "country": "US"}).status_code
        == 401
    )
    assert (
        sub_client.post(
            "/api/v1/standardize",
            json={"phone": "212-555-2368", "country": "US"},
            headers={"X-API-Key": "key-one"},
        ).status_code
        == 200
    )
    assert (
        sub_client.post(
            "/api/v1/standardize",
            json={"phone": "212-555-2368", "country": "US"},
            headers={"Authorization": "Bearer key-two"},
        ).status_code
        == 200
    )
    assert (
        sub_client.post(
            "/api/ui/api/upload",
            content=b"x" * 5000,
            headers={"Content-Type": "application/octet-stream"},
        ).status_code
        == 401
    )


def test_host_guard_and_csrf_protections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify loopback Host/X-Forwarded-Host checks and CSRF Origin/Sec-Fetch-Site blocking."""
    from fastapi.testclient import TestClient

    from entity_standardizer.server import app

    monkeypatch.delenv("ENTITY_STANDARDIZER_API_KEYS", raising=False)
    monkeypatch.setenv("ENTITY_STANDARDIZER_ALLOW_LOCAL_PATHS", "1")
    monkeypatch.setenv("ENTITY_STANDARDIZER_WORKBENCH_DIR", str(tmp_path / "wb"))
    client = TestClient(app, base_url="http://localhost")

    # Loopback hosts succeed
    for valid_host in ("localhost:8000", "127.0.0.1:8000", "[::1]:8000", "localhost"):
        assert client.get("/ui/api/capabilities", headers={"Host": valid_host}).status_code == 200

    # Non-loopback or invalid Host / X-Forwarded-Host rejected with 403 on /ui routes
    for bad_host in ("evil.example.com", "testserver", "bad host:80", "", "[::1", "[::1]:abc", "localhost:abc"):
        assert client.get("/ui/api/capabilities", headers={"Host": bad_host}).status_code == 403
    assert (
        client.get(
            "/ui/api/capabilities",
            headers={"Host": "localhost:8000", "X-Forwarded-Host": "evil.example.com"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/ui/api/capabilities",
            headers={"Host": "localhost:8000", "X-Forwarded-Host": "127.0.0.1:8000"},
        ).status_code
        == 200
    )

    # Cross-origin CSRF headers blocked with 403 on mutating /ui/api routes
    assert (
        client.post(
            "/ui/api/presets",
            json={"name": "p1", "mapping_config": {"mappings": []}},
            headers={"Host": "localhost:8000", "Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/ui/api/presets",
            json={"name": "p1", "mapping_config": {"mappings": []}},
            headers={"Host": "localhost:8000", "Origin": "null"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/ui/api/presets",
            json={"name": "p1", "mapping_config": {"mappings": []}},
            headers={"Host": "localhost:8000", "Origin": "invalid-no-netloc"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/ui/api/presets",
            json={"name": "p1", "mapping_config": {"mappings": []}},
            headers={"Host": "localhost:8000", "Origin": "http://evil.com"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/ui/api/presets",
            json={"name": "p_ok", "mapping_config": {"mappings": []}},
            headers={
                "Host": "localhost:8000",
                "Origin": "http://localhost:8000",
                "Sec-Fetch-Site": "same-origin",
            },
        ).status_code
        == 200
    )


def test_chunked_upload_limit_non_ascii_cl_and_invalid_max_mb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify streaming 413 cutoff without partial disk writes, non-ASCII Content-Length safety, and MAX_UPLOAD_MB validation."""
    import asyncio

    from entity_standardizer.server import app
    from entity_standardizer.workbench.router import max_upload_bytes

    for bad_mb in ("notanumber", "inf", "-5", "nan"):
        monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_UPLOAD_MB", bad_mb)
        limit = max_upload_bytes()
        assert isinstance(limit, int) and limit == 512 * 1024 * 1024

    monkeypatch.setenv("ENTITY_STANDARDIZER_MAX_UPLOAD_MB", "0")
    wb_dir = tmp_path / "wb"
    monkeypatch.setenv("ENTITY_STANDARDIZER_WORKBENCH_DIR", str(wb_dir))
    monkeypatch.delenv("ENTITY_STANDARDIZER_API_KEYS", raising=False)

    async def _run_raw_upload(headers: list[tuple[bytes, bytes]], chunks: list[bytes]) -> int:
        status_code = 0
        idx = 0

        async def _recv() -> dict[str, object]:
            nonlocal idx
            if idx < len(chunks):
                chunk = chunks[idx]
                idx += 1
                return {"type": "http.request", "body": chunk, "more_body": idx < len(chunks)}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(msg: dict[str, object]) -> None:
            nonlocal status_code
            if msg.get("type") == "http.response.start":
                status_code = int(msg["status"])  # type: ignore[arg-type]

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "method": "POST",
            "path": "/ui/api/upload",
            "raw_path": b"/ui/api/upload",
            "query_string": b"",
            "headers": headers,
        }
        await app(scope, _recv, _send)
        return status_code

    # Chunked streaming payload > 0 + 1 MiB multipart overhead cap without Content-Length stops cleanly with 413
    st_chunked = asyncio.run(
        _run_raw_upload(
            [
                (b"host", b"localhost:8000"),
                (b"content-type", b"multipart/form-data; boundary=----b"),
            ],
            [
                b'------b\r\nContent-Disposition: form-data; name="file"; filename="big.csv"\r\nContent-Type: text/csv\r\n\r\n'
                + b"a" * 600_000,
                b"b" * 600_000 + b"\r\n------b--\r\n",
            ],
        )
    )
    assert st_chunked == 413
    uploads_dir = wb_dir / "uploads"
    assert not uploads_dir.exists() or list(uploads_dir.iterdir()) == []

    # Non-ASCII digit Content-Length: '²' ("\xc2\xb2") passes isdigit() in Python -> must not 500
    st_sup = asyncio.run(
        _run_raw_upload(
            [
                (b"host", b"localhost:8000"),
                (b"content-length", "\u00b2".encode("utf-8")),
                (b"content-type", b"application/octet-stream"),
            ],
            [b""],
        )
    )
    assert st_sup in (400, 422)


def test_xlsx_corrupt_xml_zlib_and_formula_headers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify corrupt XML/zlib workbooks fail cleanly and CSV/XLSX formula headers are escaped."""
    import csv
    import xml.etree.ElementTree as ET
    import zipfile

    import openpyxl
    import pytest

    from entity_standardizer.workbench import io_formats
    from entity_standardizer.workbench.io_formats import (
        FileFormatSpec,
        detect_file_format,
        iter_tabular_rows,
        write_tabular_output,
        write_xlsx_sheets,
    )

    # 1. Corrupt XML inside workbook.xml -> raises ValueError instead of uncaught ET.ParseError
    bad_xml_xlsx = tmp_path / "bad_xml.xlsx"
    with zipfile.ZipFile(bad_xml_xlsx, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<<broken_xml")
    with pytest.raises(ValueError):
        detect_file_format(bad_xml_xlsx)

    # 2. Valid workbook container with corrupt worksheet XML -> iter_tabular_rows raises ValueError
    valid_xlsx = tmp_path / "valid_seed.xlsx"
    wb_tmp = openpyxl.Workbook()
    wb_tmp.active["A1"] = "name"
    wb_tmp.active["A2"] = "Alice"
    wb_tmp.save(valid_xlsx)
    wb_tmp.close()

    wb_bad_sheet = tmp_path / "bad_sheet.xlsx"
    with zipfile.ZipFile(valid_xlsx, "r") as zin, zipfile.ZipFile(wb_bad_sheet, "w") as zout:
        for item in zin.infolist():
            if item.filename == "xl/worksheets/sheet1.xml":
                zout.writestr(item.filename, b"<<corrupt_sheet")
            else:
                zout.writestr(item.filename, zin.read(item.filename))
    with pytest.raises(ValueError):
        iter_tabular_rows(wb_bad_sheet, FileFormatSpec(format="xlsx", sheet_name="Sheet"))

    # 3. Deterministic stub checks for ws is None, unexpected header exception, and corrupt row XML mid-stream
    class _StubNoneWb:
        sheetnames: list[str] = []
        active = None
        closed = False

        def close(self) -> None:
            self.closed = True

    stub_none = _StubNoneWb()
    with monkeypatch.context() as mp:
        mp.setattr(io_formats, "_open_xlsx_workbook", lambda *a, **k: stub_none)
        cols_empty, it_empty = iter_tabular_rows(valid_xlsx, FileFormatSpec(format="xlsx", sheet_name="Missing"))
    assert cols_empty == [] and list(it_empty) == [] and stub_none.closed

    class _BoomWs:
        def iter_rows(self, values_only: bool = True):
            raise RuntimeError("boom")

    class _StubBoomWb:
        sheetnames = ["Sheet"]
        active = _BoomWs()
        closed = False

        def __getitem__(self, key: str):
            return self.active

        def close(self) -> None:
            self.closed = True

    stub_boom = _StubBoomWb()
    with monkeypatch.context() as mp:
        mp.setattr(io_formats, "_open_xlsx_workbook", lambda *a, **k: stub_boom)
        with pytest.raises(RuntimeError, match="boom"):
            iter_tabular_rows(valid_xlsx, FileFormatSpec(format="xlsx", sheet_name="Sheet"))
    assert stub_boom.closed

    class _MidCorruptWs:
        def iter_rows(self, values_only: bool = True):
            yield ("name",)
            raise ET.ParseError("corrupt row")

    class _StubMidWb:
        sheetnames = ["Sheet"]
        active = _MidCorruptWs()
        closed = False

        def __getitem__(self, key: str):
            return self.active

        def close(self) -> None:
            self.closed = True

    stub_mid = _StubMidWb()
    with monkeypatch.context() as mp:
        mp.setattr(io_formats, "_open_xlsx_workbook", lambda *a, **k: stub_mid)
        cols_mid, it_mid = iter_tabular_rows(valid_xlsx, FileFormatSpec(format="xlsx", sheet_name="Sheet"))
        assert cols_mid == ["name"]
        with pytest.raises(ValueError, match="Invalid Excel"):
            list(it_mid)
    assert stub_mid.closed

    class _HeaderCorruptWs:
        def iter_rows(self, values_only: bool = True):
            raise ET.ParseError("bad header")

    class _StubHdrWb:
        sheetnames = ["Sheet"]
        active = _HeaderCorruptWs()
        closed = False

        def __getitem__(self, key: str):
            return self.active

        def close(self) -> None:
            self.closed = True

    stub_hdr = _StubHdrWb()
    with monkeypatch.context() as mp:
        mp.setattr(io_formats, "_open_xlsx_workbook", lambda *a, **k: stub_hdr)
        with pytest.raises(ValueError, match="Invalid Excel"):
            iter_tabular_rows(valid_xlsx, FileFormatSpec(format="xlsx", sheet_name="Sheet"))
    assert stub_hdr.closed

    # 4. CSV formula headers guarded when csv_formula_guard=True
    formula_cols = ["=CMD()", "+1+1", "-1+1", "@SUM(A1)", "\t=1", "\r=1", "\n=1", "normal"]
    csv_out = tmp_path / "formula_headers.csv"
    write_tabular_output(
        csv_out,
        formula_cols,
        [{c: "val" for c in formula_cols}],
        FileFormatSpec(format="csv", delimiter=","),
        csv_formula_guard=True,
    )
    with csv_out.open("r", encoding="utf-8", newline="") as fin:
        hdr = next(csv.reader(fin))
    assert hdr[:7] == ["'=CMD()", "'+1+1", "'-1+1", "'@SUM(A1)", "'\t=1", "'\r=1", "'\n=1"]
    assert hdr[7] == "normal"

    # 5. XLSX formula headers stored explicitly as text ('s') in write_tabular_output (template + fresh) & write_xlsx_sheets
    xlsx_out = tmp_path / "formula_headers.xlsx"
    write_tabular_output(
        xlsx_out,
        ["=1+1", "+A1", "safe"],
        [{"=1+1": "=2+2", "+A1": "+B1", "safe": "ok"}],
        FileFormatSpec(format="xlsx", sheet_name="Sheet1"),
    )
    xlsx_tmpl_out = tmp_path / "formula_headers_tmpl.xlsx"
    write_tabular_output(
        xlsx_tmpl_out,
        ["=1+1", "+A1", "safe"],
        [{"=1+1": "=2+2", "+A1": "+B1", "safe": "ok"}],
        FileFormatSpec(format="xlsx", sheet_name="Sheet1"),
        template_xlsx_path=xlsx_out,
    )
    multi_out = tmp_path / "multi_formula.xlsx"
    write_xlsx_sheets(
        multi_out,
        {"S1": (["=CMD()", "safe"], [{"=CMD()": "x", "safe": "y"}])},
    )
    for x_path in (xlsx_out, xlsx_tmpl_out):
        wb_chk = openpyxl.load_workbook(x_path, data_only=False)
        assert (wb_chk.active.cell(1, 1).data_type, wb_chk.active.cell(1, 1).value) == ("s", "=1+1")
        assert (wb_chk.active.cell(1, 2).data_type, wb_chk.active.cell(1, 2).value) == ("s", "+A1")
        assert wb_chk.active.cell(1, 3).value == "safe"
        wb_chk.close()
    wb_multi = openpyxl.load_workbook(multi_out, data_only=False)
    assert (wb_multi["S1"].cell(1, 1).data_type, wb_multi["S1"].cell(1, 1).value) == ("s", "=CMD()")
    wb_multi.close()


def test_company_empty_dba_fka_parens_and_redos_linear_time() -> None:
    """Verify empty DBA/FKA parenthetical branches, malformed angle emails, and linear-time execution on adversarial ReDoS inputs."""
    import time

    from entity_standardizer import (
        standardize_address,
        standardize_company,
        standardize_contact,
        standardize_email,
        standardize_job_title,
        standardize_person,
        standardize_phone,
    )

    c_empty_dba = standardize_company("Acme Corp (DBA :)")
    assert c_empty_dba.dba_name is None
    c_empty_fka = standardize_company("Acme Corp (FKA - )")
    assert c_empty_fka.fka_name is None
    c_paren = standardize_company("Acme (Holdings) Corp")
    assert c_paren.is_valid

    # Cover malformed angle-bracket email branches
    assert not standardize_email("alice@contoso.com>").is_valid
    assert not standardize_email("Alice <>").is_valid
    assert not standardize_email("Alice <a@b.com>>").is_valid

    # Warm up address/US parser caches before timing adversarial inputs
    standardize_address("123 Main St", country="US")

    t0 = time.perf_counter()
    standardize_email("<" + "a" * 5000)
    standardize_phone("212-555-2368" + " ; ext " * 2000, country="US")
    standardize_company("Acme " + "(DBA " * 5000)
    standardize_company("(((" * 2000 + "Acme Inc")
    standardize_person("Chief " * 5000 + "Executive")
    standardize_job_title("Chief " * 5000 + "Officer")
    standardize_contact(
        street1="email: " + "   " * 2000 + " a",
        organization="website: " + "   " * 2000 + " b",
    )
    standardize_address("Calle " + "123 " * 1000, country="ES")
    standardize_address("Rua " + "de " * 1000, country="BR")
    standardize_address("Jalan " + "123 " * 1000, country="ID")
    standardize_address("123 Main St " + "   " * 2000, country="US")
    from entity_standardizer.address.international.southeast_asia import SoutheastAsiaGrammar

    assert SoutheastAsiaGrammar().extract_premise_and_thoroughfare("Jalan Gajah Mada No. 19 - 26") == (
        None,
        "19 - 26",
        "Jalan Gajah Mada No. 19 - 26",
    )

    elapsed = time.perf_counter() - t0
    assert elapsed < 1.5, f"Pathological input took {elapsed:.3f}s (expected < 1.5s)"
