# Operations & Deployment Guide 🚀

Entity Standardizer provides the unified FastAPI HTTP microservice (`entity_standardizer.server:app`), started via:

```bash
uvicorn entity_standardizer.server:app --host 0.0.0.0 --port 8000
```

It exposes **29 HTTP routes** (27 `/v1/*` endpoints + `GET /health` + `GET /ready`) across:
- **Liveness & Readiness Probes**: `GET /health`, `GET /ready`
- **Joint 6-Pillar Contact Standardization, Comparison, Clustering & Batch**: `POST /v1/contact`, `POST /v1/contact/compare`, `POST /v1/contact/cluster`, `POST /v1/contact/batch`
- **Organization / Company**: `POST /v1/company`, `POST /v1/company/compare`, `POST /v1/company/deduplicate`
- **Person & Job Title**: `POST /v1/person`, `POST /v1/person/compare`, `POST /v1/person/deduplicate`, `POST /v1/job-title`
- **Email, Website URL & Social**: `POST /v1/email`, `POST /v1/email/compare`, `POST /v1/url`, `POST /v1/url/compare`, `POST /v1/social`
- **Physical Address**: `POST /v1/address`, `POST /v1/address/compare`, `POST /v1/address/deduplicate`, `POST /v1/address/autocomplete`
- **Telephone**: `POST /v1/standardize`, `POST /v1/explain`, `POST /v1/compare`, `POST /v1/deduplicate`, `POST /v1/batch`, `GET /v1/countries`, `GET /v1/countries/{identifier}`

---

## 1. Environment Variables

All operational features are **opt-in** through environment variables. With none of them set, the service runs with zero-configuration defaults suitable for local development and private VPC deployment. Legacy `ADDRESS_STANDARDIZER_*` environment variables are also recognized as backward-compatible fallbacks for the address subsystem.

| Variable | Meaning | Default |
| :--- | :--- | :--- |
| `ENTITY_STANDARDIZER_API_KEYS` | Comma-separated list of valid API keys required on `/v1/*` and `/ui/api/*` routes via `X-API-Key` or `Authorization: Bearer <key>`. | unset (auth disabled; the bundled `docker-compose.service.yml` refuses to start without it) |
| `ENTITY_STANDARDIZER_ALLOW_LOCAL_PATHS` | Set to `1`, `true`, `yes`, or `on` to enable zero-copy local disk file path inspection and export in `/ui/api/*` (auto-enabled by `entity-standardizer ui` on loopback hosts). While enabled, `/ui` requests whose `Host` header is a name other than `localhost` (IP literals are allowed) get `403`, which blocks DNS-rebinding pages. | unset (`0`, disabled) |
| `ENTITY_STANDARDIZER_LOCAL_PATHS_ROOT` | Root directory that confines local path reads/exports when `ENTITY_STANDARDIZER_ALLOW_LOCAL_PATHS=1` (paths escaping this root are rejected with `403`; alias: `ENTITY_STANDARDIZER_LOCAL_ROOT`). | process working directory |
| `ENTITY_STANDARDIZER_WORKBENCH_DIR` | Directory used by the `/ui` workbench for temporary uploads and export jobs. | `<tempdir>/entity_standardizer_workbench` |
| `ENTITY_STANDARDIZER_MAX_UPLOAD_MB` | Maximum allowed file upload size (MiB) on `/ui/api/upload` before returning `413 Payload Too Large`. | `512` |
| `ENTITY_STANDARDIZER_MAX_JSON_MB` | Maximum allowed JSON request body size (MiB) on non-upload `POST`/`PUT`/`PATCH` routes before returning `413 Payload Too Large`. | `32` |
| `ENTITY_STANDARDIZER_PRESETS_DIR` | Directory where saved field-mapping and option presets JSON files are stored. | `~/.entity_standardizer/presets` |
| `ENTITY_STANDARDIZER_FORCE_PURE` | When set to `1`, `true`, `yes`, or `on`, forces the pure-Python engine even if `_entity_standardizer_rs` is compiled (legacy fallback: `ADDRESS_STANDARDIZER_FORCE_PURE`). | unset (auto-detects Rust PyO3) |
| `ENTITY_STANDARDIZER_CACHE_URL` | Optional Redis connection URL (`redis://host:6379/0`, `rediss://...`, or `unix://...`) for shared L2 address result caching across workers (legacy fallback: `ADDRESS_STANDARDIZER_CACHE_URL`). | unset (in-process LRU + SQLite L2) |
| `SPATIAL_DB_PATH` | Optional SQLite file path for the `SpatialEngine` H3/street/municipality lookup index (`h3` + `SpatialEngine`). | unset (uses optional bundled/temp index) |
| `ENTITY_STANDARDIZER_AUDIT_ENABLED` | Set to `1`, `true`, `yes`, or `on` to automatically record low-confidence (`MANUAL_STEWARDSHIP`), registered-agent hub, and `parse_failed` address standardizations into the stewardship ledger (legacy fallback: `ADDRESS_STANDARDIZER_AUDIT_ENABLED`). | `0` (off unless ledger initialized) |
| `ENTITY_STANDARDIZER_AUDIT_MAX_ROWS` | Maximum rows retained in an in-memory audit ledger (`0` disables pruning; legacy fallback: `ADDRESS_STANDARDIZER_AUDIT_MAX_ROWS`). | `100000` |
| `ENTITY_STANDARDIZER_ALLOW_LOCALITY` | Set to `1`, `true`, `yes`, or `on` to accept city/state/postal locality-only inputs globally in `standardize_address` (legacy fallback: `ADDRESS_STANDARDIZER_ALLOW_LOCALITY`). | `0` (`True` on `POST /v1/address`) |
| `ENTITY_STANDARDIZER_CORRECT_STATE_FROM_ZIP` | Set to `1`, `true`, `yes`, or `on` to replace mismatched US state codes with the authoritative state for the 5-digit ZIP code (legacy fallback: `ADDRESS_STANDARDIZER_CORRECT_STATE_FROM_ZIP`). | `0` (reports mismatch without overwriting) |
| `ENTITY_STANDARDIZER_REFERENCE_DB` | Optional file path to a local GeoNames postal SQLite index used when `enable_reference_validation=True` (legacy fallback: `ADDRESS_STANDARDIZER_REFERENCE_DB`). | unset (uses bundled US ZIP5 provider) |

---

## 2. Health & Readiness Probes

- **`GET /health` (Liveness)**: Always returns `200 OK` with `{"status": "ok", "version": "2.1.0"}` while the process is alive.
- **`GET /ready` (Readiness)**: Returns `200 OK` with `{"status": "ready", "version": "2.1.0", "native_available": true|false}`, reporting whether the compiled Rust PyO3 native extension (`_entity_standardizer_rs`) is active.

Both `/health` and `/ready` remain open without authentication even when `ENTITY_STANDARDIZER_API_KEYS` is set, allowing Kubernetes and container orchestrators to probe the service directly.

---

## 3. API Key Authentication

Set `ENTITY_STANDARDIZER_API_KEYS` to a comma-separated list of valid secret keys to require authentication on all `/v1/*` and `/ui/api/*` routes:

```bash
export ENTITY_STANDARDIZER_API_KEYS="prod-key-1,prod-key-2"

# Authenticate via X-API-Key header:
curl -H "X-API-Key: prod-key-1" \
     -H "Content-Type: application/json" \
     -d '{"phone": "(415) 555-2671", "country": "US"}' \
     http://127.0.0.1:8000/v1/standardize

# Or via Authorization: Bearer <key> header:
curl -H "Authorization: Bearer prod-key-2" \
     -H "Content-Type: application/json" \
     -d '{"phone": "(415) 555-2671", "country": "US"}' \
     http://127.0.0.1:8000/v1/standardize
```

Requests to `/v1/*` or `/ui/api/*` with a missing or invalid key receive `401 Unauthorized` (`{"detail": "Invalid or missing API key."}`).

---

## 4. Docker & Compose Deployment

```yaml
services:
  entity-standardizer:
    build: .
    read_only: true
    tmpfs: [/tmp]
    ports: ["127.0.0.1:8000:8000"]
    environment:
      ENTITY_STANDARDIZER_API_KEYS: "${ENTITY_STANDARDIZER_API_KEYS:?Set ENTITY_STANDARDIZER_API_KEYS}"
      ENTITY_STANDARDIZER_PRESETS_DIR: "/tmp/presets"
      ENTITY_STANDARDIZER_AUDIT_ENABLED: "0"
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=2)"]
      interval: 15s
      timeout: 3s
      retries: 3
```

---

## 5. Reverse Proxy, Sizing & Scaling

- **Process scaling**: Standardization is CPU-bound and zero-network. Run `uvicorn entity_standardizer.server:app --workers N` (typically 1 worker per vCPU core) or scale container replicas horizontally. The `/ui` workbench is the exception: uploads, match/dedup sessions (the 8 most recent are kept) and exports live in one process's memory, so serve `/ui` from a single worker.
- **Lazy initialization**: Both the multi-tier SQLite cache and the stewardship audit ledger initialize lazily on first use, and SQLite connections automatically re-initialize across `os.fork()` boundaries when running under multi-worker Gunicorn/Uvicorn pre-fork servers.
- **Workbench limits**: de-duplication and matching skip any blocking-key group larger than 250 records because pair scoring is quadratic; the count is reported as `skipped_oversized_buckets` in the match scorecard and de-dup summary. `.xlsx` exports store source cells that start with `=` as text, but CSV exports copy cell text verbatim, so open untrusted CSVs in a spreadsheet app with formulas disabled.
- **Gateway termination**: Terminate TLS, enforce global rate limits, and configure request size/timeout bounds at your edge reverse proxy (Nginx, Envoy, AWS ALB, or Cloudflare).
