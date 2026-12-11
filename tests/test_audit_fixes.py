"""Regression tests for the repo-audit fixes: bucket caps, eviction safety, host guard, upload limit, xlsx text cells."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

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


# ---------------------------------------------------------------------------
# Wave 5 (P2-C): Address confidence, street tails, country hijacks,
# corporate hubs, spatial/ingestion/batch, 5 grammars, and non-Latin defaults
# ---------------------------------------------------------------------------


def test_p2c_street2_promoted_scoring_and_street_alias() -> None:
    from entity_standardizer.address import StandardizedAddress, standardize_address
    from entity_standardizer.address.confidence import (
        ERR_EMPTY_ADDRESS,
        ERR_EMPTY_STREET,
        ERR_PARSE_FAILED,
        compute_confidence_score,
    )

    std_s2 = standardize_address(
        street1="",
        street2="350 Fifth Ave",
        city="New York",
        state="NY",
        postal_code="10118",
        use_cache=False,
    )
    assert std_s2.street1 == "350 5TH AVE"
    assert (std_s2.confidence_score or 0.0) >= 0.85
    assert ERR_PARSE_FAILED not in std_s2.failure_reason_codes
    assert (
        standardize_address(
            street1="",
            street2="Suite 200",
            city="New York",
            state="NY",
            postal_code="10118",
            use_cache=False,
        ).street1
        == ""
    )
    zaf_s2 = standardize_address(
        street1="",
        street2="PO Box 500",
        city="Cape Town",
        postal_code="8001",
        country="ZAF",
        use_cache=False,
    )
    assert "PO BOX 500" in zaf_s2.street1
    assert (zaf_s2.confidence_score or 0.0) > 0.0
    assert ERR_PARSE_FAILED not in zaf_s2.failure_reason_codes

    std_alias = standardize_address(
        street="350 Fifth Ave",
        city="New York",
        state="NY",
        postal_code="10118",
        use_cache=False,
    )
    assert std_alias.street1 == "350 5TH AVE"
    assert (std_alias.confidence_score or 0.0) >= 0.85

    std_long_bytes = standardize_address(street=b"A" * 1000, use_cache=False)
    assert std_long_bytes.address_status == "parse_failed"

    empty_obj = StandardizedAddress(
        street1="",
        street2="",
        city="",
        state="",
        postal_code="",
        country="USA",
        normalized_address_key=None,
        address_status="parse_failed",
        raw_street_address="",
        is_us=True,
    )
    empty_res = compute_confidence_score(empty_obj, raw_input={"street1": "", "street2": ""})
    assert empty_res.composite_score == 0.0
    assert ERR_EMPTY_STREET in empty_res.failure_reason_codes
    assert ERR_EMPTY_ADDRESS in empty_res.failure_reason_codes
    empty_raw_res = compute_confidence_score(std_s2, raw_input={"street1": "", "street2": ""})
    assert ERR_EMPTY_STREET in empty_raw_res.failure_reason_codes


def test_p2c_street_tail_stripping_dotted_state_swap_and_country_hijacks() -> None:
    from entity_standardizer.address import standardize_address
    from entity_standardizer.address._patterns import clean_redundant_street_tail
    from entity_standardizer.address.international.base import CountryGrammarRegistry
    from entity_standardizer.address.normalization import (
        normalize_country_code,
        swap_region_city_state,
        swap_us_city_state,
    )
    from entity_standardizer.address.tables import CANADIAN_PROVINCES

    assert clean_redundant_street_tail("100 Main Ct", state="CT") == "100 Main Ct"
    assert clean_redundant_street_tail("100 Main St NE", state="NE") == "100 Main St NE"
    assert clean_redundant_street_tail("Box 512345", postal_code="12345") == "Box 512345"
    assert (
        clean_redundant_street_tail("100 Main St Hartford CT", city="Hartford", state="CT")
        == "100 Main St"
    )
    assert (
        clean_redundant_street_tail("100 Main St, CT 06103", state="CT", postal_code="06103")
        == "100 Main St"
    )

    assert swap_us_city_state("Washington", "D.C.") == ("Washington", "D.C.")
    assert swap_us_city_state("N.Y.", "Buffalo") == ("Buffalo", "N.Y.")
    assert swap_region_city_state("B.C.", "Vancouver", CANADIAN_PROVINCES) == ("Vancouver", "B.C.")
    dc_std = standardize_address(
        "1600 Pennsylvania Ave NW",
        city="Washington",
        state="D.C.",
        postal_code="20500",
        use_cache=False,
    )
    assert dc_std.city == "WASHINGTON"
    assert dc_std.state == "DC"

    assert standardize_address("100 Main St", city="Austin", country="N/A", use_cache=False).country == "USA"
    assert CountryGrammarRegistry.detect_country(country_raw="N/A") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Oak Pl") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="Suite E1 4th Fl, New York, NY") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St, Suite E1 4th Fl") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St, Suite E1 4th Floor, Chicago") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Cayman Dr, Miami, FL") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St, San Jose 95113") == "USA"
    assert CountryGrammarRegistry.detect_country(city_raw="San Jose", postal_raw="95113") == "USA"
    assert CountryGrammarRegistry.detect_country(city_raw="San Jos\u00e8", postal_raw="95113") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="10 Downing St, London SW1A 2AA") == "GBR"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Queen St, Toronto, ON") == "CAN"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St, Boston, Massachusetts 02110") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 George St, Sydney NSW 2000") == "AUS"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main, Ave, Somewhere") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St, Austin, N/A") == "USA"
    assert CountryGrammarRegistry.detect_country(raw_street="100 Main St, info@acme.com") == "USA"

    assert normalize_country_code(None, raw_street="100 Main St, Suite E1 4th Fl") == "USA"
    assert normalize_country_code(None, raw_street="100 Main St, Suite E1 4th Floor, Chicago") == "USA"
    assert normalize_country_code(None, raw_street="100 Cayman Dr, Miami, FL") == "USA"
    assert normalize_country_code(None, raw_street="100 Main St, San Jose 95113") == "USA"
    assert normalize_country_code(None, city_raw="San Jose", postal_raw="95113") == "USA"
    assert normalize_country_code(None, city_raw="San Jos\u00e8", postal_raw="95113") == "USA"
    assert normalize_country_code(None, city_raw="San Jose", postal_raw="10101") == "CRI"
    assert normalize_country_code(None, raw_street="Ugland House, Grand Cayman") == "CYM"
    assert normalize_country_code(None, raw_street="100 Main St, Austin, N/A") == "USA"
    assert normalize_country_code(None, raw_street="100 Main St, acme.com") == "USA"
    assert standardize_address("100 Main St, info@acme.com", use_cache=False).country == "USA"


def test_p2c_offline_index_cascade_and_corporate_hub_isolation() -> None:
    from types import SimpleNamespace

    from entity_standardizer.address.cascade import VerificationCascade
    from entity_standardizer.address.offline_index import OfflineReferenceIndex
    from entity_standardizer.address.registry import (
        can_safely_merge_corporate_entities,
        evaluate_corporate_risk,
        lookup_corporate_registry,
    )

    idx = OfflineReferenceIndex(":memory:")
    try:
        geo_pr = idx.geocode("100 MAIN ST||SAN JUAN|PR|00901|PRI")
        assert geo_pr["latitude"] is not None
        geo_sp = idx.geocode(
            SimpleNamespace(street1="100 Main St", state=None, postal_code=" 10001", is_us=True)
        )
        assert geo_sp["latitude"] is not None
    finally:
        idx.close()

    cascade = VerificationCascade()
    assert cascade.resolve(street1="10 Rue de la Paix", city="Paris", postal_code="75008", country="FRA") is None
    assert cascade.resolve(street1="Friedrichstr 1", city="Berlin", postal_code="10115", country="DEU") is None
    assert cascade.resolve(street1="Rua X", state="PA", country="BRA") is None
    assert cascade.resolve(normalized_address_key="10 RUE||PARIS||75008|FRA") is None
    assert cascade.resolve(street1="100 Main St", city="New York", state="NY", postal_code=10001) is not None

    assert (
        can_safely_merge_corporate_entities(
            {
                "street1": "28 LIBERTY ST",
                "city": "NEW YORK",
                "state": "NY",
                "postal_code": "10005",
                "building_key": "28 LIBERTY ST||NEW YORK|NY|10005|USA",
            },
            {
                "street1": "28 LIBERTY ST",
                "city": "NEW YORK",
                "state": "NY",
                "postal_code": "10005",
                "building_key": "28 LIBERTY ST||NEW YORK|NY|10005|USA",
            },
        )[0]
        is False
    )
    assert (
        can_safely_merge_corporate_entities(
            {
                "street1": "28 LIBERTY ST",
                "street2": "STE 999",
                "city": "NEW YORK",
                "state": "NY",
                "postal_code": "10005",
                "building_key": "28 LIBERTY ST||NEW YORK|NY|10005|USA",
                "normalized_address_key": "K999",
            },
            {
                "street1": "28 LIBERTY ST",
                "street2": "STE 999",
                "city": "NEW YORK",
                "state": "NY",
                "postal_code": "10005",
                "building_key": "28 LIBERTY ST||NEW YORK|NY|10005|USA",
                "normalized_address_key": "K999",
            },
        )[0]
        is True
    )
    assert lookup_corporate_registry("100 Park Row", "Fl 16", "New York", "NY", "10038") is None
    assert lookup_corporate_registry("100 South Church St", "", "George Town", "", "KY1-1200", country="CYM") is None

    _, foster_flags = evaluate_corporate_risk(
        {"street1": "100 MAIN ST", "street2": "FOSTER BLDG"},
        raw_input={"street1": "100 Main St, Foster Bldg"},
    )
    assert "RISK_DISGUISED_PMB" not in foster_flags

    k62 = lookup_corporate_registry("Keizersgracht 62", "", "Amsterdam", "", "1015 CS", country="NLD")
    assert k62 is not None and k62.postal_code == "1015 CS"
    k421 = lookup_corporate_registry("Keizersgracht 421", "", "Amsterdam", "", "1016 EK", country="NLD")
    assert k421 is not None and k421.postal_code == "1016 EK"


def test_p2c_spatial_engine_ingestion_batch_and_grammars(tmp_path: Any) -> None:
    import csv
    import json

    from entity_standardizer.address.batch import (
        stream_standardize_csv,
        stream_standardize_json,
        stream_standardize_jsonl,
    )
    from entity_standardizer.address.international.eastern_europe import EasternEuropeGrammar
    from entity_standardizer.address.international.eurasia import EurasiaGrammar
    from entity_standardizer.address.international.latin_america import LatinAmericaGrammar
    from entity_standardizer.address.international.mena_africa import MenaAfricaGrammar
    from entity_standardizer.address.international.southeast_asia import SoutheastAsiaGrammar
    from entity_standardizer.address.spatial.engine import SpatialEngine
    from entity_standardizer.address.spatial.ingestion import (
        OsmBuildingIngestor,
        TigerLineIngestor,
        calculate_polygon_centroid,
    )

    eng = SpatialEngine(":memory:")
    try:
        eng.insert_point("HIGHLAT|1||TEST||USA", "HIGHLAT||TEST||USA", 81.5, 26.0)
        high_res = eng.query_radius(lon=0.0, lat=80.0, radius_meters=500_000)
        assert any(abs(r.latitude - 81.5) < 1e-4 for r in high_res)
        assert eng.query_bounding_box(-180, -90, 180, 90, limit=-1) == []
        assert eng.query_radius(lon=-74.0, lat=40.7, limit=0) == []
        assert eng.query_radius(lon=0.0, lat=89.0, radius_meters=105_000) == []
        assert eng.query_street_segments(-180, -90, 180, 90, limit=-1) == []
        la_bway = eng.resolve({"street1": "250 BROADWAY", "city": "LOS ANGELES", "state": "CA", "country": "USA"})
        assert la_bway.stage != 2
        assert TigerLineIngestor(eng).ingest_segments(
            [{"street_name": "BAD ST", "from_number": 1, "to_number": 9, "start_lat": 999.0, "start_lon": -74.0, "end_lat": 40.7, "end_lon": -74.0}]
        ) == 0
        assert (
            OsmBuildingIngestor(eng).ingest_features(
                [
                    {
                        "geometry": {"type": "Point", "coordinates": [-73.98, 40.74]},
                        "properties": {"addr:housenumber": 100, "addr:street": "Main St", "addr:postcode": 10001},
                    }
                ]
            )
            == 1
        )
    finally:
        eng.close()

    lon, lat = calculate_polygon_centroid([[-10.0, 0.0], [0.0, 1.0], [175.0, 0.0]])
    assert -180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0
    lon2, _ = calculate_polygon_centroid([[-179.0, 0.0], [179.0, 0.0]])
    assert -180.0 <= lon2 <= 180.0

    class _StubGeocoder:
        def geocode_batch(self, batch: list[tuple[str, str, str, str, str]]) -> dict[str, dict[str, Any]]:
            return {bid: {"latitude": 30.26, "longitude": -97.74, "precision": "ROOFTOP"} for bid, *_ in batch}

    csv_in = tmp_path / "bom.csv"
    csv_out = tmp_path / "bom_out.csv"
    csv_audit = tmp_path / "bom_audit.csv"
    csv_in.write_bytes(b"\xef\xbb\xbfstreet1,city,state,postal_code\n=CMD|calc,Austin,TX,78701\n")
    assert (
        stream_standardize_csv(
            str(csv_in),
            str(csv_out),
            max_workers=2,
            geocode=True,
            geocoder=_StubGeocoder(),
            enable_geocoding=True,
            audit_csv_path=str(csv_audit),
        )
        == 1
    )
    with open(csv_out, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
        assert rows[0]["latitude"] == "30.26"
    with open(csv_audit, encoding="utf-8") as fh:
        audit_rows = list(csv.DictReader(fh))
        assert len(audit_rows) >= 1
        assert any(str(v).startswith("'=CMD") for v in audit_rows[0].values())

    jsonl_in = tmp_path / "bom.jsonl"
    jsonl_out = tmp_path / "bom_out.jsonl"
    jsonl_audit = tmp_path / "bom_jsonl_audit.csv"
    jsonl_in.write_bytes(
        b"\xef\xbb\xbf" + json.dumps({"street1": "=1+1 St", "city": "Austin", "state": "TX", "postal_code": "78701"}).encode("utf-8") + b"\n"
    )
    assert (
        stream_standardize_jsonl(
            str(jsonl_in),
            str(jsonl_out),
            max_workers=1,
            geocode=True,
            geocoder=_StubGeocoder(),
            enable_geocoding=True,
            audit_csv_path=str(jsonl_audit),
        )
        == 1
    )
    assert len(jsonl_out.read_text(encoding="utf-8").splitlines()) == 1

    json_in = tmp_path / "bom.json"
    json_out = tmp_path / "bom_out.json"
    json_audit = tmp_path / "bom_json_audit.csv"
    json_in.write_bytes(
        b"\xef\xbb\xbf" + json.dumps([{"street1": "=2+2 St", "city": "Austin", "state": "TX", "postal_code": "78701"}]).encode("utf-8")
    )
    assert (
        stream_standardize_json(
            str(json_in),
            str(json_out),
            max_workers=1,
            geocode=True,
            geocoder=_StubGeocoder(),
            enable_geocoding=True,
            audit_csv_path=str(json_audit),
        )
        == 1
    )
    assert len(json.loads(json_out.read_text(encoding="utf-8"))) == 1

    assert EurasiaGrammar().parse([], {"street1": "15 Rustaveli Ave, Tbilisi, AL", "country": "GEO"}).country_iso3 == "GEO"
    assert SoutheastAsiaGrammar().parse([], {"street1": "12 Jalan Ampang, Kuala Lumpur, AL", "country": "MYS"}).country_iso3 == "MYS"
    assert EasternEuropeGrammar().parse([], {"street1": "Narodni 10, Praha, UnknownRegion", "country": "CZE"}).country_iso3 == "CZE"
    assert MenaAfricaGrammar().parse([], {"street1": "100 Sandton Dr, Johannesburg, AL", "country": "ZAF"}).country_iso3 == "ZAF"
    assert LatinAmericaGrammar().parse([], {"street1": "Rua X, 123, Maceio, AL", "country": "BRA"}).country_iso3 == "BRA"
    assert LatinAmericaGrammar().parse([], {"street1": "Av Boa Viagem 100, Recife, PE", "country": "BRA"}).country_iso3 == "BRA"
    assert LatinAmericaGrammar().parse([], {"street1": "Av Reforma 100, Monterrey, NL", "country": "MEX"}).country_iso3 == "MEX"
    assert LatinAmericaGrammar().parse([], {"street1": "Av Madero 10, Colima, COL", "country": "MEX"}).country_iso3 == "MEX"
    assert LatinAmericaGrammar().parse([], {"street1": "Av Hidalgo 5, Toluca, MEX", "country": "MEX"}).country_iso3 == "MEX"


def test_p2c_non_latin_default_country_none() -> None:
    import json

    import duckdb
    import pyarrow as pa
    from fastapi.testclient import TestClient

    from entity_standardizer import (
        cluster_contact_records,
        compare_addresses,
        deduplicate_addresses,
    )
    from entity_standardizer.arrow import register_duckdb_udfs, standardize_addresses_arrow
    from entity_standardizer.mcp.server import handle_mcp_request
    from entity_standardizer.server import create_app

    jp_addr = "東京都渋谷区神南1-1-1"
    with TestClient(create_app()) as client:
        api_resp = client.post("/v1/address", json={"street1": jp_addr})
        assert api_resp.status_code == 200
        assert api_resp.json()["country"] == "JPN"

    assert compare_addresses(jp_addr, jp_addr).address_a.country == "JPN"
    assert deduplicate_addresses([jp_addr])[0].golden_address.country == "JPN"
    clusters = cluster_contact_records([{"street1": jp_addr, "person_name": "Taro Yamada"}])
    assert len(clusters) == 1

    mcp_res = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "standardize_address", "arguments": {"street1": jp_addr}},
        }
    )
    assert json.loads(mcp_res["result"]["content"][0]["text"])["country"] == "JPN"

    tbl = pa.table({"address": [jp_addr]})
    out_tbl = standardize_addresses_arrow(tbl)
    assert out_tbl.column("address_country_iso2").to_pylist() == ["JP"]

    con = duckdb.connect(":memory:")
    try:
        register_duckdb_udfs(con)
        row = con.execute("SELECT es_standardize_address(?, NULL)", [jp_addr]).fetchone()
        assert row is not None and row[0] is not None
    finally:
        con.close()


def test_p2d_lexical_vanity_idd_and_invisible_chars() -> None:
    from entity_standardizer import standardize_phone
    from entity_standardizer.normalization import (
        decode_vanity_phone,
        extract_extension,
        strip_invisible_format_chars,
        strip_leading_label,
    )

    assert strip_invisible_format_chars("\u200b415-\u2060555-2671\ufeff") == "415-555-2671"
    assert strip_leading_label("Desk #2: 415-555-2671") == "415-555-2671"
    assert strip_leading_label("Office 2 - 415-555-2671") == "415-555-2671"
    assert strip_leading_label("Office 212-555-0199") == "212-555-0199"

    assert extract_extension("415-555-2671 x104 Office") == ("415-555-2671", "104")
    assert extract_extension("6123 4567 ext 104 Office") == ("6123 4567", "104")
    assert extract_extension("415-555-2671/x104") == ("415-555-2671", "104")
    assert extract_extension("+1-415-555-2671 (24/7)") == ("+1-415-555-2671", None)

    assert decode_vanity_phone("6123 4567 Office") == ("6123 4567", None)
    assert decode_vanity_phone("415-555-2671 Reception") == ("415-555-2671", None)
    assert decode_vanity_phone("1-800-FLOWERS")[0] == "1-800-3569377"
    assert decode_vanity_phone("800-555-HELP")[0] == "800-555-4357"

    au_office = standardize_phone("6123 4567 Office", country="AU")
    assert au_office.e164 == "+61234567" and au_office.extension is None
    au_ext = standardize_phone("6123 4567 ext 104 Office", country="AU")
    assert au_ext.e164 == "+61234567" and au_ext.extension == "104"
    au_nsn = standardize_phone("02 6123 4567 Office", country="AU")
    assert au_nsn.e164 == "+61261234567" and au_nsn.extension is None
    us_ext = standardize_phone("415-555-2671 x104 Office", country="US")
    assert us_ext.e164 == "+14155552671" and us_ext.extension == "104"
    us_slash = standardize_phone("415-555-2671/x104", country="US")
    assert us_slash.e164 == "+14155552671" and us_slash.extension == "104"

    p_desk = standardize_phone("Desk #2: 415-555-2671", country="US")
    assert p_desk.e164 == "+14155552671"
    p_off2 = standardize_phone("Office 2 - 415-555-2671", country="US")
    assert p_off2.e164 == "+14155552671"
    p_area = standardize_phone("Office 212-555-0199", country="US")
    assert p_area.e164 == "+12125550199"
    p_idd_us = standardize_phone("+011 44 20 7946 0958", country="US")
    assert p_idd_us.e164 == "+442079460958"
    p_idd_gb = standardize_phone("+011 44 20 7946 0958", country="GB")
    assert p_idd_gb.e164 == "+442079460958"
    p_uk_leeds = standardize_phone("+0113 496 0000", country="GB")
    assert p_uk_leeds.e164 == "+441134960000"
    p_cf = standardize_phone("\u200b415-555-2671", country="US")
    assert p_cf.e164 == "+14155552671"
    p_cf_ext = standardize_phone("415-555-2671\u200b x104", country="US")
    assert p_cf_ext.e164 == "+14155552671" and p_cf_ext.extension == "104"
    p_24 = standardize_phone("+1-415-555-2671 24hrs", country="US")
    assert p_24.e164 == "+14155552671" and p_24.extension is None
    p_247 = standardize_phone("415-555-2671 24/7", country="US")
    assert p_247.e164 == "+14155552671" and p_247.extension is None
    assert standardize_phone("855-508-401k-2", country="US").e164 == "+85550840152"
    p_call = standardize_phone("Call 1-800-FLOWERS ext. 402! (Customer Care)")
    assert p_call.e164 == "+18003569377" and p_call.vanity_alias == "1-800-FLOWERS"


def test_p2d_address_hint_metro_state_resolution() -> None:
    from types import SimpleNamespace

    from entity_standardizer.standardizer import _extract_address_hint

    assert _extract_address_hint({"city": "Perth", "state": "WA", "postal_code": "6000"}) == ("AU", "WA")
    assert _extract_address_hint({"city": "Perth", "state": "WA"}) == ("AU", "WA")
    assert _extract_address_hint({"city": "Recife", "state": "PE"}) == ("BR", "PE")
    assert _extract_address_hint({"city": "Monterrey", "state": "NL"}) == ("MX", "NL")
    assert _extract_address_hint({"city": "Los Angeles", "state": "California"}) == ("US", "CA")
    assert _extract_address_hint({"city": "Seattle", "state": "WA", "postal_code": "98101"}) == ("US", "WA")
    assert _extract_address_hint({"city": "Paris", "state": "TX"}) == ("US", "TX")
    assert _extract_address_hint({"city": "London", "state": "ON"}) == ("CA", "ON")
    assert _extract_address_hint({"city": "London", "postal_code": "M5V 2T6"}) == ("CA", None)
    assert _extract_address_hint({"city": "Toronto", "state": "Ontario"}) == ("CA", "ON")
    assert _extract_address_hint({"city": "Sydney", "state": "NSW", "postal_code": "2000"}) == ("AU", "NSW")
    assert _extract_address_hint({"city": "Fremantle", "state": "WA", "postal_code": "6160"}) == ("AU", "WA")
    assert _extract_address_hint({"city": "Geelong North", "state": "VIC", "postal_code": "3215"}) == ("AU", "VIC")
    assert _extract_address_hint({"city": "San Jose", "postal_code": "95113"}) == ("US", None)
    assert _extract_address_hint({"city": "Toronto", "postal_code": "M5V 2T6"}) == ("CA", None)
    assert _extract_address_hint(SimpleNamespace(city="Recife", state="PE", country=None, country_iso2=None, country_code=None, country_iso3=None, postal_code=None, zip_code=None, zip=None, postcode=None)) == ("BR", "PE")


def test_p2d_batch_csv_jsonl_and_duckdb_blocking(tmp_path: Path) -> None:
    import csv
    import json

    import duckdb

    from entity_standardizer import batch_standardize_phones, stream_standardize_csv, stream_standardize_jsonl
    from entity_standardizer.arrow import register_duckdb_udfs
    from entity_standardizer.batch import _coerce_country_scalar, _coerce_phone_scalar

    assert _coerce_phone_scalar(None) is None
    assert _coerce_phone_scalar(True) is None
    assert _coerce_phone_scalar(float("nan")) is None
    assert _coerce_phone_scalar(float("inf")) is None
    assert _coerce_phone_scalar(4155552671.0) == "4155552671"
    assert _coerce_phone_scalar(415.5) == "415.5"
    assert _coerce_country_scalar(True) is None
    assert _coerce_country_scalar(840) == "840"

    batch_res = batch_standardize_phones(
        [
            {"phone": 4155552671.0, "country": 840},
            {"phone": False, "country": False},
            4155552671.0,
        ]
    )
    assert batch_res[0].e164 == "+14155552671"
    assert batch_res[1].is_valid is False
    assert batch_res[2].e164 == "+14155552671"

    csv_in = tmp_path / "phones.csv"
    csv_out = tmp_path / "phones_out.csv"
    csv_in.write_bytes(
        b"\xef\xbb\xbfphone,city,state,country\n555-2671,Los Angeles,CA,,extra_col\n"
    )
    with pytest.raises(ValueError, match="same file"):
        stream_standardize_csv(csv_in, csv_in)
    assert stream_standardize_csv(csv_in, csv_out) == 1
    with csv_out.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
        assert rows[0]["phone_e164"] == "+14155552671"

    jsonl_in = tmp_path / "phones.jsonl"
    jsonl_out = tmp_path / "phones_out.jsonl"
    jsonl_in.write_bytes(
        b"\xef\xbb\xbf"
        + json.dumps({"phone": 4155552671.0, "country": 840}).encode("utf-8")
        + b"\n"
    )
    with pytest.raises(ValueError, match="same file"):
        stream_standardize_jsonl(jsonl_in, jsonl_in)
    assert stream_standardize_jsonl(jsonl_in, jsonl_out) == 1
    out_obj = json.loads(jsonl_out.read_text(encoding="utf-8").strip())
    assert out_obj["standardized_phone"]["e164"] == "+14155552671"

    bad_jsonl = tmp_path / "bad.jsonl"
    bad_jsonl.write_text('["not-an-object"]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        stream_standardize_jsonl(bad_jsonl, tmp_path / "bad_out.jsonl")

    con = duckdb.connect(":memory:")
    try:
        register_duckdb_udfs(con, default_country="US")
        row = con.execute("SELECT phone_blocking_keys('+33 45552671')").fetchone()
        assert row is not None
        assert "+13345552671" not in row[0]
    finally:
        con.close()


def test_p2d_batch_e164_parity_and_dedup_ui_decoupling() -> None:
    from entity_standardizer import _native_dispatch as nd

    samples_us = [
        "+33 1 42 68 53 00 poste 104",
        "+49 30 123456 Durchwahl 42",
        "+1 415-555-2671 (x104)",
        "415-555-2671 p104",
        "415-555-2671/x104",
        "415-555-2671 (office)",
        "+1-415-555-2671 24hrs",
        "415-555-2671 24/7",
        "855-508-401k-2",
        "1-800-AB-C",
        "Desk #2: 415-555-2671",
        "Office 2 - 415-555-2671",
        "\u200b415-555-2671",
    ]
    expected_us = [
        "+33142685300",
        "+4930123456",
        "+14155552671",
        "+14155552671",
        "+14155552671",
        "+14155552671",
        "+14155552671",
        "+14155552671",
        None,
        None,
        "+14155552671",
        "+14155552671",
        "+14155552671",
    ]

    saved_mod = nd._native_mod
    try:
        nd._native_mod = None
        assert nd.standardize_batch_e164_dispatch(samples_us, "1") == expected_us
        assert nd.standardize_batch_e164_dispatch(["02 1234 5678"], "39") == ["+390212345678"]
        assert nd.standardize_batch_e164_dispatch(["01 42 68 53 00"], "33") == ["+33142685300"]
        assert nd.standardize_batch_e164_dispatch(["6123 4567 Office"], "61") == ["+6161234567"]
    finally:
        nd._native_mod = saved_mod

    if saved_mod is not None:
        assert nd.standardize_batch_e164_dispatch(samples_us, "1") == expected_us
        assert nd.standardize_batch_e164_dispatch(["02 1234 5678"], "39") == ["+390212345678"]
        assert nd.standardize_batch_e164_dispatch(["01 42 68 53 00"], "33") == ["+33142685300"]
        assert nd.standardize_batch_e164_dispatch(["6123 4567 Office"], "61") == ["+6161234567"]

    html_src = (REPO / "entity_standardizer" / "workbench" / "static" / "index.html").read_text(encoding="utf-8")
    js_src = (REPO / "entity_standardizer" / "workbench" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="dedup-switchboard"' in html_src
    assert 'id="dedup-signals-box"' in html_src
    assert '.dedup-sig-cb' in js_src
    assert '$("dedup-switchboard").value' in js_src


def test_p2e_web_brand_stem_and_url_key_parity() -> None:
    from entity_standardizer import compare_urls, standardize_url
    from entity_standardizer.web import extract_registrable_domain

    dom_bt, _, _, stem_bt = extract_registrable_domain("www.b-and-t.com")
    assert dom_bt == "b-and-t.com"
    assert stem_bt == "B AND T"

    _, _, _, stem_the = extract_registrable_domain("the-acme-group.com")
    assert stem_the == "ACME"

    _, _, _, stem_inc = extract_registrable_domain("northstar-inc.com")
    assert stem_inc == "NORTHSTAR"

    u_gh = standardize_url("https://alice.github.io/docs")
    assert u_gh.domain == "alice.github.io"
    assert u_gh.public_suffix == "github.io"

    u_vc = standardize_url("https://bob.vercel.app/")
    assert u_vc.domain == "bob.vercel.app"
    assert u_vc.public_suffix == "vercel.app"

    u_docs = standardize_url("https://docs.acme.com/api")
    u_shop = standardize_url("https://shop.acme.com/api")
    assert u_docs.url_key == "docs.acme.com/api"
    assert u_shop.url_key == "shop.acme.com/api"
    assert u_docs.url_key != u_shop.url_key
    cmp_dom = compare_urls(u_docs, u_shop)
    assert cmp_dom.is_match is True and cmp_dom.match_type == "SAME_REGISTRABLE_DOMAIN"

    u_q1 = standardize_url("https://acme.com/search?b=2&a=1")
    u_q2 = standardize_url("https://acme.com/search?a=1&b=2")
    u_q3 = standardize_url("https://acme.com/search?a=1&b=3")
    assert u_q1.url_key == u_q2.url_key == "acme.com/search?a=1&b=2"
    assert u_q3.url_key != u_q1.url_key
    assert standardize_url("user@acme.com").is_valid is False
    assert standardize_url("https://user@acme.com").is_valid is False
    assert standardize_url("https://acme.com/contact?email=info@acme.com").is_valid is True


def test_p2e_joint_cross_healing_guards_and_suite_hub() -> None:
    from entity_standardizer import compare_contacts, standardize_contact

    # M2-16: mailto prefix stripped without leaking MAILTO into street1; 4-label bare domain preserved
    c_mailto = standardize_contact(street1="100 Main St, mailto:alice@acme.com")
    assert c_mailto.email is not None and c_mailto.email.email == "alice@acme.com"
    assert "MAILTO" not in (c_mailto.address.street1 or "")

    c_mailto_angle = standardize_contact(street1="100 Main St <mailto:alice@acme.com>")
    assert c_mailto_angle.email is not None and c_mailto_angle.email.email == "alice@acme.com"
    assert "MAILTO" not in (c_mailto_angle.address.street1 or "")

    c_bare4 = standardize_contact(street1="100 Main St, Web: shop.acme.co.uk", postal_code="SW1A 2AA", country="GB")
    assert c_bare4.website is not None and c_bare4.website.url == "https://shop.acme.co.uk"
    assert ".UK" not in (c_bare4.address.street1 or "")

    # M2-17: email rescue skips @ inside URL query, strips empty wrappers, and ignores bad email in person
    c_url_q = standardize_contact(street1="100 Main St, https://acme.com/contact?email=info@acme.com")
    assert c_url_q.website is not None and c_url_q.website.domain == "acme.com"
    assert c_url_q.email is None

    c_bad_then_good = standardize_contact(street1="100 Main St, bad@bad..com, info@acme.com")
    assert c_bad_then_good.email is not None and c_bad_then_good.email.email == "info@acme.com"

    c_wrap_paren = standardize_contact(organization="Acme Corp (Email: billing@acme.com)")
    assert c_wrap_paren.organization is not None and c_wrap_paren.organization.legal_name == "ACME CORP"
    assert c_wrap_paren.organization.base_name == "ACME" and c_wrap_paren.organization.raw_input == "Acme Corp"

    c_wrap_angle = standardize_contact(organization="Acme Corp <Email: billing@acme.com>")
    assert c_wrap_angle.organization is not None and c_wrap_angle.organization.base_name == "ACME"

    c_person_angle = standardize_contact(
        person_name="Robert Smith <bad@bad..domain.com>",
        email="real@acme.com",
    )
    assert c_person_angle.person is not None and c_person_angle.person.full_name == "ROBERT SMITH"
    assert standardize_contact(person_name="<bad@bad..domain.com>", email="real@acme.com").person is None

    # M2-14 & M2-15: invalid email-rescued person and sentinel/1-letter inferred orgs rejected
    c_org_em = standardize_contact(email="acme.holdings@widgets.com")
    assert c_org_em.person is None

    assert standardize_contact(website="https://x.com").organization is None
    assert standardize_contact(website="https://unknown.io").organization is None
    assert standardize_contact(email="alice@unknown.io").organization is None

    # M2-18 & M2-19: ccTLD beats legal suffix; +44 doesn't clobber GmbH addr; NANP protected
    c_ch = standardize_contact(
        organization="Zurich Tech GmbH",
        email="info@zurichtech.ch",
        street1="Bahnhofstrasse 1",
        city="Zurich",
        postal_code="8001",
    )
    assert c_ch.address.country == "CHE"

    c_uk_de = standardize_contact(
        organization="Siemens GmbH",
        street1="Wittelsbacherplatz 2",
        city="Munich",
        phone="+44 20 7946 0912",
    )
    assert c_uk_de.address.country == "DEU"
    assert c_uk_de.phone.e164 == "+442079460912"

    c_us_de_email = standardize_contact(phone="212-555-0199", email="hans@acme.de")
    assert c_us_de_email.phone.e164 == "+12125550199"
    assert c_us_de_email.phone.country_iso2 == "US"

    c_us_de_addr = standardize_contact(
        phone="(212) 555-0199",
        email="hans@acme.de",
        street1="Friedrichstrasse 10",
        city="Berlin",
        postal_code="10117",
    )
    assert c_us_de_addr.phone.e164 == "+12125550199"
    assert c_us_de_addr.address.country == "DEU"

    # M2-33: Hub/CMRA shared address only -> SHARED_HUB_OR_CMRA_ADDRESS non-match
    cmp_hub = compare_contacts(
        {
            "person_name": "Alice Smith",
            "organization": "Acme Holdings LLC",
            "street1": "1209 North Orange St",
            "city": "Wilmington",
            "state": "DE",
            "postal_code": "19801",
            "country": "US",
        },
        {
            "person_name": "Bob Jones",
            "organization": "Beta Ventures Inc",
            "street1": "1209 N Orange St",
            "city": "Wilmington",
            "state": "DE",
            "postal_code": "19801",
            "country": "US",
        },
    )
    assert cmp_hub.is_match is False
    assert cmp_hub.match_type == "SHARED_HUB_OR_CMRA_ADDRESS"


def test_p2e_person_and_job_title_fixes() -> None:
    from entity_standardizer import (
        compare_persons,
        deduplicate_persons,
        split_compound_persons,
        standardize_job_title,
        standardize_person,
    )

    # M2-26 & M2-28: Mixed-case surnames Do/Ea, dotted initials E. A. / H.W., Ph. D, Smith I., Nguyen Vi
    p_do = standardize_person("John Minh Do")
    assert p_do.last_name == "DO" and p_do.credentials == []
    assert standardize_person("John Smith, DO").credentials == ["DO"]
    assert standardize_person("John Smith D.O.").credentials == ["DO"]

    p_eap = standardize_person("E. A. Poe")
    assert (p_eap.first_name, p_eap.middle_name, p_eap.last_name, p_eap.credentials) == (
        "E",
        "A",
        "POE",
        [],
    )
    p_hw = standardize_person("George H.W. Bush")
    assert p_hw.last_name == "BUSH" and p_hw.credentials == []
    assert standardize_person("Jane Smith, Ph. D").credentials == ["PHD"]

    p_smith_i = standardize_person("Smith, I.")
    assert (p_smith_i.last_name, p_smith_i.first_name, p_smith_i.generational_suffix) == (
        "SMITH",
        "I",
        None,
    )
    p_john_i = standardize_person("John Smith, I")
    assert p_john_i.generational_suffix == "I" and p_john_i.last_name == "SMITH"
    p_ng_vi = standardize_person("Nguyen, Vi")
    assert (p_ng_vi.last_name, p_ng_vi.first_name, p_ng_vi.generational_suffix) == (
        "NGUYEN",
        "VI",
        None,
    )
    p_vi_sfx = standardize_person("John Smith, VI")
    assert p_vi_sfx.generational_suffix == "VI"

    # M2-27: East Asian "Na" preserved; <N/A> & &lt;null&gt; rejected
    p_na_li = standardize_person("Na Li")
    assert p_na_li.first_name == "NA" and p_na_li.last_name == "LI"
    assert "PLACEHOLDER_STRIPPED" not in p_na_li.healing_actions
    assert standardize_person("NA Enis Hulli").first_name == "ENIS"
    assert standardize_person("<N/A>").is_valid is False
    assert standardize_person("&lt;null&gt;").is_valid is False

    # M2-24: ALL-CAPS & particle surnames not mistaken for credentials
    p_vdb = standardize_person("VAN DER BEEK, JAMES")
    assert p_vdb.first_name == "JAMES" and p_vdb.last_name == "VAN DER BEEK" and p_vdb.credentials == []
    p_vdb2 = standardize_person("Van Der Beek, JAMES")
    assert p_vdb2.first_name == "JAMES" and p_vdb2.last_name == "VAN DER BEEK" and p_vdb2.credentials == []

    # M2-28: Job titles
    ea = standardize_job_title("Executive Assistant to the CEO")
    assert ea.seniority_level == "ENTRY" and ea.is_executive is False
    sad = standardize_job_title("Senior Assistant Director")
    assert sad.seniority_level == "DIRECTOR" and sad.is_executive is True
    cc = standardize_job_title("Chief Counsel")
    assert cc.seniority_level == "C_SUITE" and cc.is_executive is True

    # M2-20, M2-21, M2-22, M2-23: Person comparison & transitive dedup guards
    cmp_gen_dim = compare_persons("Al Smith Jr.", "Albert Smith Sr.")
    assert cmp_gen_dim.is_match is False and cmp_gen_dim.match_type == "GENERATIONAL_SUFFIX_CONFLICT"
    cmp_diff_gen = compare_persons("John Smith Jr.", "Jane Doe Sr.")
    assert cmp_diff_gen.is_match is False and cmp_diff_gen.match_type == "NO_MATCH"

    dedup_sfx = deduplicate_persons(["John Smith Jr.", "John Smith", "John Smith Sr."])
    assert len(dedup_sfx) >= 2
    for cl in dedup_sfx:
        sfxs = {m.generational_suffix for m in cl.members if m.generational_suffix}
        assert len(sfxs) <= 1

    assert compare_persons("Michael David O'Brien", "John Michael O'Brien").is_match is False
    assert compare_persons("John David O'Brien", "John Obrien").is_match is True
    assert compare_persons("X F M L", "F M L").is_match is False
    assert compare_persons("Bob Smith", "Roberta Smith").is_match is False

    # M2-25: split_compound_persons nested couples, comma-creds, middle initials
    nested = split_compound_persons("Mr. & Mrs. John & Jane Smith")
    assert [(p.salutation, p.full_name) for p in nested] == [
        ("MR", "JOHN SMITH"),
        ("MRS", "JANE SMITH"),
    ]
    nested_diff_last = split_compound_persons("Mr. & Mrs. John Doe & Jane Smith")
    assert [p.full_name for p in nested_diff_last] == ["JOHN DOE", "JANE SMITH"]

    comma_creds = split_compound_persons("Smith, John & Jane, MD")
    assert [p.full_name for p in comma_creds] == ["JOHN SMITH", "JANE SMITH"]
    assert comma_creds[1].credentials == ["MD"]

    both_comma_creds = split_compound_persons("John Smith, MD & Jane Doe, CPA")
    assert [(p.full_name, p.credentials) for p in both_comma_creds] == [
        ("JOHN SMITH", ["MD"]),
        ("JANE DOE", ["CPA"]),
    ]

    mid_init = split_compound_persons("John A. & Jane B. Smith")
    assert [p.full_name for p in mid_init] == ["JOHN A SMITH", "JANE B SMITH"]


def test_p2e_matcher_scoring_dedup_group_and_identifiers() -> None:
    from entity_standardizer import (
        BlockingRule,
        CrossSystemMatcher,
        MatchDisposition,
        SignalEvidence,
        classify_rep_entity,
        cluster_contact_records,
        compare_addresses,
        compare_external_ids,
        deduplicate_addresses,
        explain_and_score_entities,
        standardize_advisor_group,
        standardize_crd,
        standardize_external_id,
        synthesize_scored_match,
    )

    # M2-30: CrossSystemMatcher single dict, int key_fn, within-rule mode, greedy disposition
    single_m = CrossSystemMatcher(
        {"id": "L1", "grp": 42, "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
        {"id": "R1", "grp": 42, "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
    )
    m_res, _, _ = single_m.match([BlockingRule(name="GRP", key_fn=lambda r: r["grp"])])
    assert len(m_res) == 1

    # Within-rule both_unmatched stops L1 matching R2 after L1 matched R1; either_unmatched stops if both matched
    left_rows = [
        {"id": "L1", "k": "K", "e": "E1", "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
        {"id": "L2", "k": "K", "e": "E1", "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
    ]
    right_rows = [
        {"id": "R1", "k": "K", "e": "E1", "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
        {"id": "R2", "k": "K", "e": "E1", "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
    ]
    m_both, _, _ = CrossSystemMatcher(left_rows, right_rows).match(
        [BlockingRule(name="B", key_fn=lambda r: r["k"], mode="both_unmatched")]
    )
    assert len(m_both) == 2 and {(x.left_id, x.right_id) for x in m_both} == {("L1", "R1"), ("L2", "R2")}

    m_either, _, _ = CrossSystemMatcher(left_rows, right_rows).match(
        [BlockingRule(name="E", key_fn=lambda r: r["e"], mode="either_unmatched")]
    )
    assert len(m_either) == 3

    # Greedy runner-up gets POTENTIAL_MATCH disposition & second greedy rule skips already matched
    g_m, g_pot, _ = CrossSystemMatcher(
        [{"id": "L1", "k": "K", "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"}],
        [
            {"id": "R1", "k": "K", "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
            {"id": "R2", "k": "K", "person_name": "Jane Doe", "organization": "Acme LLC", "email": "jane@acme.com"},
        ],
    ).match(
        [
            BlockingRule(name="G1", key_fn=lambda r: r["k"], mode="greedy_scored"),
            BlockingRule(name="G2", key_fn=lambda r: r["k"], mode="greedy_scored"),
        ]
    )
    assert len(g_m) == 1
    assert len(g_pot) == 1 and g_pot[0].disposition == MatchDisposition.POTENTIAL_MATCH.value

    # M2-31 & M2-32 & M2-33: Hard conflict penalty cap, mononyms, hub/CMRA & suite conflict scoring
    hard_res = synthesize_scored_match(
        [
            SignalEvidence("EXTERNAL_ID", 0.97, "ext match"),
            SignalEvidence("FINRA_CRD", 0.45, "crd diff", is_conflict=True),
        ],
        hard_id_matched=True,
    )
    assert hard_res.is_match is False and hard_res.score <= 0.55

    mon_same = explain_and_score_entities(
        {"person_name": "Cher", "city": "Los Angeles", "state": "CA", "country": "US"},
        {"person_name": "Cher", "city": "Los Angeles", "state": "CA", "country": "US"},
    )
    assert "PERSON_MONONYM_MATCH" in mon_same.matched_signals

    mon_part = explain_and_score_entities({"person_name": "Cher"}, {"person_name": "Cher Bono"})
    assert "PERSON_NAME" not in mon_part.conflicting_signals

    mon_diff = explain_and_score_entities({"person_name": "Cher"}, {"person_name": "Madonna"})
    assert "PERSON_NAME" in mon_diff.conflicting_signals

    hub_scored = explain_and_score_entities(
        {"person_name": "Alice Smith", "street1": "1209 N Orange St", "city": "Wilmington", "state": "DE", "postal_code": "19801", "country": "US"},
        {"person_name": "Bob Jones", "street1": "1209 N Orange St", "city": "Wilmington", "state": "DE", "postal_code": "19801", "country": "US"},
    )
    assert "SHARED_HUB_OR_CMRA_ADDRESS" in hub_scored.matched_signals
    assert hub_scored.is_match is False

    suite_scored = explain_and_score_entities(
        {"street1": "50 Hudson Yards Suite 100", "city": "New York", "state": "NY", "postal_code": "10001", "country": "US"},
        {"street1": "50 Hudson Yards Suite 200", "city": "New York", "state": "NY", "postal_code": "10001", "country": "US"},
    )
    assert "SAME_BUILDING_DIFFERENT_UNIT" in suite_scored.matched_signals
    assert "ADDRESS_UNIT" in suite_scored.conflicting_signals

    # M2-34 & M2-35: US ZIP3-state check, distinct cities, transitive unit dedup guard
    assert compare_addresses("100 Main St, Boston 02110", "100 Main St, Miami FL").is_match is False
    assert compare_addresses("100 Main St, Springfield, IL", "100 Main St, Chicago, IL").is_match is False

    addr_clusters = deduplicate_addresses(
        [
            "50 Hudson Yards Suite 100, New York NY 10001",
            "50 Hudson Yards, New York NY 10001",
            "50 Hudson Yards Suite 200, New York NY 10001",
        ]
    )
    assert len(addr_clusters) >= 2

    # M2-36 & M2-37: Stub-chaining blocked, order-independent phone clustering, switchboard auto-detect, clean rec IDs
    stub_clusters = cluster_contact_records(
        [
            {"id": "1", "name": "Alice Walker", "phone": "800-869-3326"},
            {"id": None, "phone": "800-869-3326"},
            {"id": "3", "name": "Robert Miller", "phone": "800-869-3326"},
        ]
    )
    assert len(stub_clusters) == 3
    assert ("rec-2",) in [c.record_ids for c in stub_clusters]

    order_a = cluster_contact_records(
        [
            {"id": "A", "name": "Alice Walker", "phone": "800-869-3326"},
            {"id": "B1", "name": "Bob Miller", "phone": "800-869-3326"},
            {"id": "B2", "name": "Bob Miller", "phone": "800-869-3326"},
        ]
    )
    order_b = cluster_contact_records(
        [
            {"id": "B1", "name": "Bob Miller", "phone": "800-869-3326"},
            {"id": "B2", "name": "Bob Miller", "phone": "800-869-3326"},
            {"id": "A", "name": "Alice Walker", "phone": "800-869-3326"},
        ]
    )
    assert {frozenset(c.record_ids) for c in order_a} == {frozenset(c.record_ids) for c in order_b} == {
        frozenset({"A"}),
        frozenset({"B1", "B2"}),
    }

    sw_clusters = cluster_contact_records(
        [
            {"id": "1", "name": "Alice Alpha", "phone": "+12125550199"},
            {"id": "2", "name": "Bob Beta", "phone": "+12125550199"},
            {"id": "3", "name": "Carol Gamma", "phone": "+12125550199"},
            {"id": "4", "name": "Dave Delta", "phone": "+12125550199"},
        ]
    )
    assert len(sw_clusters) == 4

    # M2-38 & M2-39: Advisor group placeholders & empty CRD prefix
    assert classify_rep_entity("N/A") == "INDIVIDUAL"
    assert standardize_advisor_group("N/A").is_valid is False
    assert classify_rep_entity("UNASSIGNED") == "HOUSE_ACCOUNT"

    crd_empty = standardize_crd("CRD #")
    assert crd_empty.is_valid is False and crd_empty.canonical_id is None
    assert standardize_external_id("123\u00b2", allow_alpha=False).is_valid is False
    assert compare_external_ids("00123", "123", id_type="crd").is_match is True


def test_p3_geonames_eircode_and_docs_executable_examples() -> None:
    from datetime import datetime, timezone

    from entity_standardizer import (
        cluster_contact_records,
        evaluate_calling_window,
        resolve_timezones,
        standardize_contact,
        standardize_job_title,
    )
    from entity_standardizer.address.reference.geonames import postal_candidates

    # M6-06: Ireland (IE) 3-char Eircode routing key & UK Crown Dependencies (JE/GG/IM) outward codes
    assert "D02" in postal_candidates("IE", "D02X285")
    assert "D02" in postal_candidates("IE", "D02 X285")
    assert "JE2" in postal_candidates("JE", "JE24WE")
    assert "GY1" in postal_candidates("GG", "GY11AA")
    assert "IM1" in postal_candidates("IM", "IM11AE")
    assert "SW1A" in postal_candidates("GB", "SW1A2AA")

    # Executable README.md & docs/quickstart.md contact example
    contact = standardize_contact(
        street1="350 Fifth Ave Tel: 555-2368",
        city="New York",
        postal_code="10118",
        organization="The Acme Holdings, Inc. (DBA Acme Cloud) /DE/",
        person_name="Smith, Jr., Dr. Bob J., MD",
        job_title='["SVP of Eng", "Director"]',
        email="Bob.Smith+crm@gmial.com",
        website="http://www.acme.com/?utm_source=linkedin",
    )
    assert contact.address.street1 == "350 5TH AVE"
    assert contact.address.state == "NY"
    assert contact.phone.e164 == "+12125552368"
    assert contact.organization is not None
    assert contact.organization.legal_name == "ACME HOLDINGS INC"
    assert contact.organization.dba_name == "ACME CLOUD"
    assert contact.organization.company_key == "ACME HOLDINGS|INC"
    assert contact.person is not None and contact.person.person_root_key == "SMITH|ROBERT"
    assert contact.job_title is not None and contact.job_title.is_executive is True
    assert contact.email is not None and contact.email.email == "bobsmith@gmail.com"
    assert contact.website is not None and contact.website.domain == "acme.com"

    # Executable docs/quickstart.md & docs/developer_cookbook.md cluster_contact_records examples
    quick_clusters = cluster_contact_records([
        {"organization": "Acme LLC", "email": "info@acme.com", "phone": "(415) 555-2671"},
        {"organization": "The Acme L.L.C.", "phone": "+1 415 555 2671", "website": "https://www.acme.com"},
    ])
    assert len(quick_clusters) == 1
    assert quick_clusters[0].linkage_reasons

    cook_clusters = cluster_contact_records([
        {"organization": "Pacific Investment Management Company (PIMCO)", "phone": "(949) 555-0140"},
        {"organization": "PIMCO LLC", "phone": "+1 949-555-0140", "email": "inst@pimco.com"},
        {"organization": "PIMCO", "email": "inst@pimco.com", "website": "https://www.pimco.com"},
    ])
    assert len(cook_clusters) == 1

    # Executable docs/developer_cookbook.md calling-window example & SDK README job title normalization
    tzs = resolve_timezones("US", "415")
    window = evaluate_calling_window(tzs, utc_dt=datetime(2026, 10, 24, 18, 0, tzinfo=timezone.utc))
    assert window.is_callable_now is True
    assert window.timezones == ("America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles")
    assert standardize_job_title("SVP & CCO").normalized_title == "SENIOR VICE PRESIDENT AND CHIEF COMPLIANCE OFFICER"
    assert standardize_job_title("EVP & GC").normalized_title == "EXECUTIVE VICE PRESIDENT AND GENERAL COUNSEL"



