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


def test_p2a_arrow_duckdb_and_dedup_country_forwarding() -> None:
    """Verify P2-A Arrow struct replacement, empty batch handling, DuckDB UDF nulls, and default_country forwarding."""
    import duckdb
    import pyarrow as pa

    from entity_standardizer.arrow import (
        prepare_matching_arrow,
        register_duckdb_udfs,
        standardize_arrow,
    )
    from entity_standardizer.dedup import generate_phone_blocking_keys

    # Existing struct column replaced rather than failing with duplicate column
    existing_tbl = pa.table({"phone": ["(415) 555-2671"], "phone_standardized": ["stale"]})
    out_struct = standardize_arrow(
        existing_tbl, phone_col="phone", as_struct=True, output_prefix="phone_"
    )
    assert out_struct.column_names.count("phone_standardized") == 1
    assert out_struct.column("phone_standardized").to_pylist()[0]["e164"] == "+14155552671"

    # Empty RecordBatch returns empty RecordBatch preserving enriched schema
    empty_batch = pa.RecordBatch.from_arrays([pa.array([], type=pa.string())], names=["phone"])
    enriched_empty = prepare_matching_arrow(empty_batch, phone_col="phone")
    assert isinstance(enriched_empty, pa.RecordBatch)
    assert enriched_empty.num_rows == 0
    assert "phone_e164" in enriched_empty.schema.names

    # Explicit default_country in blocking keys and DuckDB re-registration / null handling
    gb_keys = generate_phone_blocking_keys("020 7946 0958", default_country="GB")
    assert "e164:+442079460958" in gb_keys

    con = duckdb.connect(":memory:")
    try:
        register_duckdb_udfs(con, default_country="US")
        register_duckdb_udfs(con, default_country="GB")
        row = con.execute(
            """
            SELECT
                standardize_phone_e164(NULL),
                phone_blocking_keys(NULL),
                phone_blocking_keys(''),
                phone_blocking_keys('020 7946 0958'),
                es_standardize_social(NULL, 'X'),
                es_standardize_contact_key(NULL, NULL, NULL, NULL, NULL)
            """
        ).fetchone()
        assert row[0] is None
        assert row[1] is None
        assert row[2] == []
        assert "e164:+442079460958" in row[3]
        assert row[4] is None
        assert row[5] is None
    finally:
        con.close()


def test_p2a_web_joint_server_and_workbench_hardening(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify P2-A URL ValueError guard, contact coercion/empty split, _SafeJSONResponse, /v1/address ImportError, and live inspect."""
    import json

    from entity_standardizer import server as srv_mod
    from entity_standardizer.joint import standardize_contact
    from entity_standardizer.web import standardize_url
    from entity_standardizer.workbench import router as wb_router_mod

    # Invalid IPv6 URL returns invalid StandardizedUrl instead of crashing
    bad_url = standardize_url("http://[::1")
    assert not bad_url.is_valid

    # Compound person splitter returning [] + non-string contact kwargs
    c_nbsp = standardize_contact(person_name="&nbsp;")
    assert c_nbsp.person is None
    c_coerced = standardize_contact(
        street1=12345,
        phone=4155552671,
        organization=True,
        person_name={"a": 1},
        email=["x"],
        default_country=123,
    )
    assert c_coerced.phone is not None and c_coerced.phone.e164 == "+14155552671"

    # _SafeJSONResponse coerces NaN / +/-Inf to null cleanly
    rendered = srv_mod._SafeJSONResponse(
        {"nan": float("nan"), "inf": [float("inf"), -float("inf"), 1.5], "tup": (float("nan"), "ok")}
    ).body
    assert json.loads(rendered) == {"nan": None, "inf": [None, None, 1.5], "tup": [None, "ok"]}

    client = TestClient(create_app())

    def _raise_importerror(**_kw):
        raise ImportError("missing optional geocoder")

    with monkeypatch.context() as mp:
        mp.setattr(srv_mod, "standardize_address", _raise_importerror)
        resp = client.post("/v1/address", json={"street1": "100 Main St", "country": "US"})
        assert resp.status_code == 400
        assert "missing optional geocoder" in resp.json()["detail"]

    def _raise_bad_inspect(*_a, **_kw):
        raise ValueError("bad live inspect input")

    with monkeypatch.context() as mp:
        mp.setattr(wb_router_mod, "standardize_contact", _raise_bad_inspect)
        r_live = client.post("/ui/api/live/inspect", json={"mode": "single", "entity_a": {"street1": "100 Main St"}})
        assert r_live.status_code == 400
        assert "bad live inspect input" in r_live.json()["detail"]


def test_p2a_mcp_hardening_and_branch_paths(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """Verify MCP JSON-RPC envelope validation, type coercion helpers, allow_nan=False, and stdio constant guard."""
    import io
    import json
    import sys

    from entity_standardizer.mcp import server as mcp_srv

    # Non-dict request / invalid jsonrpc / invalid id / non-dict params
    r_not_dict = mcp_srv.handle_mcp_request([1, 2])  # type: ignore[arg-type]
    assert r_not_dict is not None and r_not_dict["error"]["code"] == -32600

    r_bad_ver = mcp_srv.handle_mcp_request({"jsonrpc": "1.0", "id": 1, "method": "ping"})
    assert r_bad_ver is not None and r_bad_ver["id"] == 1 and r_bad_ver["error"]["code"] == -32600

    r_bad_ver_id = mcp_srv.handle_mcp_request({"jsonrpc": "1.0", "id": True, "method": "ping"})
    assert r_bad_ver_id is not None and r_bad_ver_id["id"] is None and r_bad_ver_id["error"]["code"] == -32600

    for bad_id in (True, float("nan")):
        r_id = mcp_srv.handle_mcp_request({"jsonrpc": "2.0", "id": bad_id, "method": "ping"})
        assert r_id is not None and r_id["id"] is None and r_id["error"]["code"] == -32600

    r_bad_params = mcp_srv.handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1, 2]})
    assert r_bad_params is not None and r_bad_params["error"]["code"] == -32600

    # tools/call omitted arguments vs non-dict arguments
    r_no_args = mcp_srv.handle_mcp_request(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "standardize_phone"}}
    )
    assert r_no_args is not None and "result" in r_no_args

    r_bad_args = mcp_srv.handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "standardize_phone", "arguments": "bad"},
        }
    )
    assert r_bad_args is not None and r_bad_args["error"]["code"] == -32602

    # _safe_float / _safe_int / _safe_list / _safe_dict & error conversion (-32602)
    r_ok_flt = mcp_srv.handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "compare_phones",
                "arguments": {"phone_a": "4155552671", "phone_b": "+14155552671", "fuzzy_threshold": 0.9},
            },
        }
    )
    assert r_ok_flt is not None and "result" in r_ok_flt

    for bad_thresh in (True, float("nan"), float("inf"), "bad"):
        r_flt_err = mcp_srv.handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "compare_phones",
                    "arguments": {"phone_a": "4155552671", "phone_b": "4155552671", "fuzzy_threshold": bad_thresh},
                },
            }
        )
        assert r_flt_err is not None and r_flt_err["error"]["code"] == -32602

    r_auto_none = mcp_srv.handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "autocomplete_address", "arguments": {"prefix": "1600", "max_results": None}},
        }
    )
    assert r_auto_none is not None and "result" in r_auto_none

    for bad_int in (True, "5"):
        r_int_err = mcp_srv.handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "autocomplete_address", "arguments": {"prefix": "1600", "max_results": bad_int}},
            }
        )
        assert r_int_err is not None and r_int_err["error"]["code"] == -32602

    r_list_none = mcp_srv.handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "deduplicate_phones", "arguments": {"phones": None}},
        }
    )
    assert r_list_none is not None and "result" in r_list_none
    r_list_bad = mcp_srv.handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "deduplicate_phones", "arguments": {"phones": "bad"}},
        }
    )
    assert r_list_bad is not None and r_list_bad["error"]["code"] == -32602

    r_dict_none = mcp_srv.handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "compare_contacts", "arguments": {"contact_a": None, "contact_b": None}},
        }
    )
    assert r_dict_none is not None and "result" in r_dict_none
    r_dict_bad = mcp_srv.handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "compare_contacts", "arguments": {"contact_a": "bad", "contact_b": {}}},
        }
    )
    assert r_dict_bad is not None and r_dict_bad["error"]["code"] == -32602

    # Stdio main() rejects non-standard NaN JSON constant with -32700
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}\n'),
    )
    assert mcp_srv.main() == 0
    err_out = json.loads(capsys.readouterr().out.strip())
    assert err_out["error"]["code"] == -32700


def test_p2a_registries_and_phone_cache_concurrency(tmp_path: Path) -> None:
    """Verify P2-A thread-safe registries, escaped cache keys, closed SQLiteCache error, and swap-before-close."""
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor

    from entity_standardizer.cache import (
        SQLiteCache,
        configure_cache,
        get_cache_stats,
        get_default_cache,
        make_cache_key,
    )
    from entity_standardizer.registries import (
        get_registry_snapshot,
        register_brand_lineage_overrides,
        reset_custom_registries,
    )

    assert make_cache_key("a|b", "US", "US") != make_cache_key("a\\|b", "US", "US")
    assert make_cache_key("415|555", "US", "US") != make_cache_key("555", "415|US", "US")

    sc = SQLiteCache(":memory:")
    sc.close()
    with pytest.raises(sqlite3.ProgrammingError):
        sc.get("k")

    def _reg_worker(idx: int) -> dict:
        register_brand_lineage_overrides([(f"TESTBRAND{idx}", "FAM")])
        return get_registry_snapshot()

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_reg_worker, i) for i in range(12)]
            for f in futs:
                assert "brand_lineage_prefixes" in f.result()
    finally:
        reset_custom_registries()

    def _cache_worker(idx: int) -> dict:
        if idx % 3 == 0:
            configure_cache(l1_max_size=64, sqlite_path=tmp_path / f"p_{idx % 2}.sqlite")
        _ = get_default_cache()
        return get_cache_stats()

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_cache_worker, i) for i in range(9)]
            for f in futs:
                assert "phone" in f.result()
    finally:
        configure_cache(l1_max_size=4096, sqlite_path=None)


def test_p2a_address_cache_redis_offline_seed_and_env_ref(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify P2-A address cache, Redis pending_clear, metadata round-trip, OfflineIndex hardening, seed coords, and ref cache."""
    import sqlite3
    import zipfile
    from types import SimpleNamespace

    from entity_standardizer.address.cache import SQLiteCache as AddrSQLiteCache, make_cache_key as addr_key
    from entity_standardizer.address.cache_backends import RedisCacheBackend, deserialize_value, serialize_value
    from entity_standardizer.address.offline_index import OfflineReferenceIndex
    from entity_standardizer.address.offline_seed_data import SEED_ROOFTOP_RECORDS
    from entity_standardizer.address.reference.base import ReferencePlace
    from entity_standardizer.address.reference.geonames import build_geonames_index
    from entity_standardizer.address.reference.validation import (
        ReferenceValidation,
        _close_env_provider_cache,
        get_env_reference_provider,
    )
    from entity_standardizer.address.standardizer import standardize_address

    # 1. Address cache key preserves empty country and tolerates read-only SQLite OperationalError
    assert addr_key("100 Main St", country=None) != addr_key("100 Main St", country="USA")

    addr_db = tmp_path / "addr_ro.sqlite"
    l2 = AddrSQLiteCache(db_path=str(addr_db), max_entries=10)
    ro_conn = None
    try:
        l2.set("k_ok", "ok_value")
        with l2._get_conn() as rw_conn:
            rw_conn.execute("INSERT OR REPLACE INTO l2_address_cache (cache_key, payload) VALUES ('k_bad', '{bad-json')")
        ro_conn = sqlite3.connect(f"{addr_db.as_uri()}?mode=ro", uri=True)
        ro_conn.row_factory = sqlite3.Row
        with monkeypatch.context() as mp:
            mp.setattr(l2, "_get_conn", lambda: ro_conn)
            assert l2.get("k_ok") == "ok_value"
            assert l2.get("k_bad") is None
    finally:
        if ro_conn is not None:
            ro_conn.close()
        l2.close()

    # 2. Metadata & ReferenceValidation round-trip + Redis pending_clear paths
    std_meta = standardize_address("100 Main St, New York, NY 10001", use_cache=False)
    std_meta.explanation = [{"step": "POSTAL_VERIFIED", "detail": "ok"}]
    std_meta.field_confidence = {"postal_code": 0.99}
    std_meta.alternatives = [{"street1": "100 MAIN ST", "confidence_score": 0.9}]
    std_meta.reference_validation = ReferenceValidation(
        status="confirmed",
        provider="geonames",
        country="US",
        postal_code="10001",
        matched_place=ReferencePlace(
            country="US",
            postal_code="10001",
            place_name="New York",
            admin1_code="NY",
            latitude=40.75,
            longitude=-73.99,
            provider="geonames",
        ),
        checks=["postal"],
        candidate_places=["New York"],
        detail="matched",
    )
    rt_meta = deserialize_value(serialize_value(std_meta))
    assert rt_meta.explanation == std_meta.explanation
    assert rt_meta.field_confidence == {"postal_code": 0.99}
    assert rt_meta.alternatives == std_meta.alternatives
    assert rt_meta.reference_validation is not None
    assert rt_meta.reference_validation.matched_place is not None
    assert rt_meta.reference_validation.matched_place.place_name == "New York"

    std_meta.reference_validation = ReferenceValidation(status="not_checked", country="US", matched_place=None)
    rt_none_place = deserialize_value(serialize_value(std_meta))
    assert rt_none_place.reference_validation is not None and rt_none_place.reference_validation.matched_place is None

    class _FakeRedis:
        def __init__(self) -> None:
            self.data: dict[str, bytes] = {}
            self.fail = False

        def get(self, k: str) -> bytes | None:
            if self.fail:
                raise ConnectionError("down")
            return self.data.get(k)

        def set(self, k: str, v: str, ex: int | None = None) -> None:
            if self.fail:
                raise ConnectionError("down")
            self.data[k] = v.encode("utf-8")

        def delete(self, *ks: str) -> int:
            if self.fail:
                raise ConnectionError("down")
            return sum(1 for k in ks if self.data.pop(k, None) is not None)

        def scan_iter(self, match: str = "*", count: int = 500):
            if self.fail:
                raise ConnectionError("down")
            pref = match[:-1] if match.endswith("*") else match
            return [k for k in list(self.data.keys()) if k.startswith(pref)]

    now = [100.0]
    fc = _FakeRedis()
    rb = RedisCacheBackend(client=fc, prefix="p2a:", retry_after=10.0, clock=lambda: now[0])
    rb.set("k_stale", "old")
    fc.fail = True
    assert rb.get("k_stale") is None  # trips down_until
    rb.clear()  # clear() while down -> _pending_clear = True
    assert rb._pending_clear is True
    assert rb.get("k_stale") is None  # hits _flush_pending_clear while paused
    now[0] = 111.0  # past retry_after while still failing
    assert rb.get("k_stale") is None  # hits _flush_pending_clear except Exception
    now[0] = 125.0  # usable again but still failing -> clear() except Exception
    rb.clear()
    fc.fail = False
    now[0] = 140.0
    assert rb.get("k_stale") is None  # flushes pending clear and removes p2a:k_stale
    assert "p2a:k_stale" not in fc.data
    assert rb.delete("k_stale") is False  # usable miss on delete

    # Exercise set() and delete() error handlers when usable but Redis raises
    fc.fail = True
    rb.set("k_fail_set", "val")  # sets _down_until = 150.0
    now[0] = 160.0
    assert rb.delete("k_fail_set") is False  # sets _down_until = 170.0
    fc.fail = False

    # 3. OfflineReferenceIndex & corrected seed coordinates
    by_street = {r["street1"]: r for r in SEED_ROOFTOP_RECORDS}
    assert (by_street["ONE EMBARCADERO CENTER"]["latitude"], by_street["ONE EMBARCADERO CENTER"]["longitude"]) == (
        37.7946,
        -122.3999,
    )
    assert (by_street["100 WILSHIRE BLVD"]["latitude"], by_street["100 WILSHIRE BLVD"]["longitude"]) == (
        34.0169,
        -118.4998,
    )

    idx = OfflineReferenceIndex(":memory:")
    try:
        assert idx.resolve_coordinates({"street1": "100 MAIN ST"}) is None
        assert (
            idx.resolve_coordinates(
                SimpleNamespace(
                    normalized_address_key=None,
                    building_key=None,
                    street1="ONE EMBARCADERO CENTER",
                    postal_code="%",
                    state="CA",
                )
            )
            is None
        )
        assert (
            idx.resolve_coordinates(
                SimpleNamespace(
                    normalized_address_key=None,
                    building_key=None,
                    street1="100 MAIN ST",
                    postal_code="   ",
                    state="CA",
                )
            )
            is None
        )
        assert (
            idx.resolve_coordinates(
                SimpleNamespace(
                    normalized_address_key=None,
                    building_key=None,
                    street1="9999999999999999999999999 MAIN ST",
                    postal_code="10001",
                    state="NY",
                )
            )
            is None
        )

        ro_swap_db = tmp_path / "swap_ro.sqlite"
        swap_idx = OfflineReferenceIndex(str(ro_swap_db))
        swap_idx.close()

        def _fail_ro(_conn):
            raise sqlite3.OperationalError("attempt to write a readonly database")

        with monkeypatch.context() as mp:
            mp.setattr(idx, "_init_schema", _fail_ro)
            idx.hot_swap(str(ro_swap_db))
        assert idx.count() >= 1
    finally:
        idx.close()

    # 4. GeoNames env reference provider cache & lifecycle
    def _make_gn_db(name: str, postal: str) -> Path:
        z_path = tmp_path / f"{name}.zip"
        with zipfile.ZipFile(z_path, "w") as zf:
            zf.writestr("US.txt", f"US\t{postal}\tTestCity\tNew York\tNY\tNew York\t061\t\t\t40.75\t-73.99\t4\n")
        db_p = tmp_path / f"{name}.sqlite"
        build_geonames_index(db_p, source=z_path)
        return db_p

    db1 = _make_gn_db("gn1", "10001")
    db2 = _make_gn_db("gn2", "10002")
    try:
        monkeypatch.setenv("ENTITY_STANDARDIZER_REFERENCE_DB", str(db1))
        p1 = get_env_reference_provider()
        p2 = get_env_reference_provider()
        assert p1 is not None and p1 is p2

        p1.close()
        p3 = get_env_reference_provider()
        assert p3 is not None and p3 is not p1

        monkeypatch.setenv("ENTITY_STANDARDIZER_REFERENCE_DB", str(db2))
        p4 = get_env_reference_provider()
        assert p4 is not None and p4 is not p3 and len(p4.lookup_postal("US", "10002")) == 1

        monkeypatch.delenv("ENTITY_STANDARDIZER_REFERENCE_DB", raising=False)
        assert get_env_reference_provider() is None

        monkeypatch.setenv("ENTITY_STANDARDIZER_REFERENCE_DB", str(db1))
        assert get_env_reference_provider() is not None
        _close_env_provider_cache()
        _close_env_provider_cache()
    finally:
        monkeypatch.delenv("ENTITY_STANDARDIZER_REFERENCE_DB", raising=False)
        _close_env_provider_cache()


# ---------------------------------------------------------------------------
# Wave 4 (P2-B): UTF-16 surrogates, TCPA timezones, phone/NANP/trunks, A/S
# ---------------------------------------------------------------------------


def test_p2b_safe_json_response_sanitizes_lone_surrogates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from fastapi.testclient import TestClient

    from entity_standardizer import _native_dispatch as nd
    from entity_standardizer.server import _SafeJSONResponse, create_app

    resp = _SafeJSONResponse({"ok": "hello", "bad": "a\ud800b", "nested": ["\udfff", 42]})
    decoded = json.loads(resp.body.decode("utf-8"))
    assert decoded["ok"] == "hello"
    assert decoded["bad"] == "a?b"
    assert decoded["nested"] == ["?", 42]

    client = TestClient(create_app())
    api_resp = client.post(
        "/v1/standardize",
        content=b'{"phone": "+1 415 555 2671 \\ud800"}',
        headers={"Content-Type": "application/json"},
    )
    assert api_resp.status_code == 200
    assert "?" in api_resp.json()["raw_input"]

    class _SurrogateRejectingNative:
        @staticmethod
        def fold_unicode_digits_rs(val: str) -> tuple[str, bool]:
            val.encode("utf-8")
            return val, False

    monkeypatch.setattr(nd, "_native_mod", _SurrogateRejectingNative())
    assert nd.fold_unicode_digits_dispatch("+1 415 \ud800") == ("+1 415 \ud800", False)
    assert nd.fold_unicode_digits_dispatch("+1 415") == ("+1 415", False)


def test_p2b_tcpa_timezone_registry_and_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from entity_standardizer import intelligence
    from entity_standardizer.registry import CountryDialRegistry

    for tz_list in list(intelligence.US_STATE_TIMEZONES.values()) + list(
        intelligence.CA_PROVINCE_TIMEZONES.values()
    ):
        for tz_name in tz_list:
            assert "El_Paso" not in tz_name
            assert ZoneInfo(tz_name) is not None

    for tz_list in intelligence.COUNTRY_PRIMARY_TIMEZONES.values():
        for tz_name in tz_list:
            assert ZoneInfo(tz_name) is not None

    assert "AQ" not in intelligence.COUNTRY_PRIMARY_TIMEZONES
    assert intelligence.resolve_timezones("AQ", None) == ("UTC",)
    for iso2 in CountryDialRegistry._BY_ISO2:
        if iso2 != "AQ":
            assert iso2 in intelligence.COUNTRY_PRIMARY_TIMEZONES

    assert intelligence.resolve_timezones("US", "TX") == ("America/Chicago", "America/Denver")
    assert intelligence.resolve_timezones(None, "TX") == ("America/Chicago", "America/Denver")
    assert intelligence.resolve_timezones("CA", "ON") == ("America/Toronto",)
    assert intelligence.resolve_timezones("CA", "NT") == ("America/Yellowknife",)
    assert intelligence.resolve_timezones("CA", "PE") == ("America/Halifax",)
    assert intelligence.resolve_timezones("CA", "NU") == ("America/Iqaluit",)
    assert intelligence.resolve_timezones(None, "ON") == ("America/Toronto",)
    assert intelligence.resolve_timezones("AU", "WA") == intelligence.COUNTRY_PRIMARY_TIMEZONES["AU"]

    assert intelligence._FALLBACK_TZ_OFFSETS["Australia/Sydney"] == 10.0
    assert intelligence._FALLBACK_TZ_OFFSETS["Asia/Kolkata"] == 5.5
    assert intelligence._FALLBACK_TZ_OFFSETS["America/St_Johns"] == -3.5

    assert intelligence._resolve_tzinfo("Asia/Kolkata") is not None

    def _raise_not_found(name: str) -> object:
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(intelligence, "ZoneInfo", _raise_not_found)
    assert intelligence._resolve_tzinfo("Asia/Kolkata").utcoffset(None).total_seconds() == 5.5 * 3600
    assert (
        intelligence._resolve_tzinfo("America/St_Johns").utcoffset(None).total_seconds()
        == -3.5 * 3600
    )
    assert intelligence._resolve_tzinfo("Unknown/Nonexistent").utcoffset(None).total_seconds() == 0


def test_p2b_nanp_scope_ascii_digits_short_code_and_prefixes() -> None:
    from entity_standardizer import standardize_phone
    from entity_standardizer._native_dispatch import (
        extract_digits_dispatch,
        standardize_batch_e164_dispatch,
    )
    from entity_standardizer.nanp import infer_nanp_npa_from_context, resolve_nanp_npa

    assert resolve_nanp_npa("123", fallback_iso2="GB") == ("US", None, False)
    invalid_npa = standardize_phone("+1 123-456-7890", country="GB")
    assert invalid_npa.country_iso2 == "US"

    assert infer_nanp_npa_from_context("AU", "WA") is None
    au_wa = standardize_phone("555-2368", address_context={"country": "AU", "state": "WA"})
    assert not (au_wa.e164 or "").startswith("+1206")

    short_res = standardize_phone(
        "999",
        country="GB",
        address_context={"country": "US", "state": "NY"},
    )
    assert short_res.country_iso2 == "GB"
    assert short_res.region_code != "NY"

    assert extract_digits_dispatch("123²٠০①") == "123"
    batch = standardize_batch_e164_dispatch(["02079460912", "123²4567890"], "1")
    assert len(batch) == 2

    us_sep = standardize_phone("+1 415 555 267", country="FR")
    assert us_sep.country_iso2 != "FR"
    assert not (us_sep.e164 or "").startswith("+33")

    gb_sep = standardize_phone("+44 12345678", country="US")
    assert gb_sep.country_iso2 != "US"


def test_p2b_trunk_prefixes_and_company_us_as_parity() -> None:
    from entity_standardizer import standardize_company, standardize_phone
    from entity_standardizer._native_dispatch import normalize_company_tokens_dispatch

    assert standardize_phone("+375 80 17 200 1234").e164 == "+375172001234"
    assert standardize_phone("+375 0 17 200 1234").e164 == "+375172001234"
    assert standardize_phone("+375 8 17 200 1234").e164 == "+375172001234"
    assert standardize_phone("+375 800 123 4567").e164 == "+3758001234567"

    assert standardize_phone("+7 8 495 123 4567").e164 == "+74951234567"
    assert standardize_phone("+993 8 12 345678").e164 == "+99312345678"
    assert standardize_phone("+692 1 625 1234").e164 == "+6926251234"

    dom_by = standardize_phone("37580172001234", country="BY")
    assert dom_by.e164 == "+375172001234"

    assert standardize_company("U.S. A/S").company_key == "US|AS"
    native_tokens = normalize_company_tokens_dispatch("U.S. A/S")
    assert native_tokens is None or native_tokens == (["US", "AS"], False, True)
