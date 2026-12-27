# AGENTS.md - Working in Entity-Standardizer

Guidance for AI coding agents and contributors. See [CONTRIBUTING.md](CONTRIBUTING.md), [llms.txt](llms.txt), [llms-full.txt](llms-full.txt), [docs/ai_agent_guide.md](docs/ai_agent_guide.md), [docs/developer_cookbook.md](docs/developer_cookbook.md), [docs/api_reference.md](docs/api_reference.md), and [docs/api_endpoints.md](docs/api_endpoints.md) for the master specifications.

## What this is

A unified multi-national **Entity, Organization, Person, Web, Address, and Telephone Standardization, Bidirectional Cross-Healing, and Entity Resolution Engine** (`entity_standardizer/`) with optional native Rust PyO3 acceleration (`src/lib.rs`, `_entity_standardizer_rs`). It parses, cleans, cross-heals, validates, compares, and deduplicates companies (**ISO 20275 ELF**), persons & job titles, emails/URLs/social handles (**RFC 5321/5322 / IDNA / eTLD+1**), physical addresses (**USPS Publication 28 / UPU S42 / ISO 19160-4**), and telephone numbers (**ITU-T E.164 / E.123 / RFC 3966 / NANP**) across all 249 ISO-3166-1 countries and territories. Exposes a Python API, CLI (`entity-standardizer`), FastAPI HTTP microservice (`entity_standardizer.server:app`), Model Context Protocol server (`entity-standardizer-mcp`), Arrow/Polars/DuckDB integrations, and TypeScript, Go, and .NET SDKs.

## Layout

| Path | Contents |
| :--- | :--- |
| `entity_standardizer/__init__.py` | Unified top-level namespace exporting all 6 entity standardization & comparison pillars |
| `entity_standardizer/company.py` | `StandardizedCompany`, `standardize_company`, `compare_companies`, `deduplicate_companies` (ISO 20275 ELF, diacritics, SEC `/DE/`, DBA/FKA/branch/Series extraction) |
| `entity_standardizer/person.py` | `StandardizedPerson`, `StandardizedJobTitle`, `standardize_person`, `split_compound_persons`, `standardize_job_title`, `compare_persons`, `deduplicate_persons`, `is_organization_name` |
| `entity_standardizer/web.py` | `StandardizedEmail`, `StandardizedUrl`, `StandardizedSocial`, `standardize_email`, `standardize_url`, `standardize_social`, `compare_emails`, `compare_urls`, sentinel domain guard |
| `entity_standardizer/joint.py` | `StandardizedContact`, `ContactComparisonResult`, `CrossHealingAction`, `standardize_contact`, `batch_standardize_contacts`, `compare_contacts` |
| `entity_standardizer/models.py`, `standardizer.py` | `StandardizedPhone`, `CountryDialPlan`, `standardize_phone`, `validate_phone`, `format_*`, `mask_phone` |
| `entity_standardizer/registry.py`, `registry_data.py`, `nanp.py` | Universal 249 ISO-3166-1 country & ITU calling code registry and NANP (`+1`) 25-country / 50-state NPA resolver |
| `entity_standardizer/dedup.py` | `compare_phones`, `deduplicate_phones`, `compare_addresses`, `deduplicate_addresses`, `generate_phone_blocking_keys`, and 6-pillar `cluster_contact_records` |
| `entity_standardizer/scoring.py`, `calibration.py`, `matcher.py`, `group.py`, `identifiers.py`, `registries.py` | Entity Resolution v2 engine: `TermFrequencyStats`, `FellegiSunterModel`, `explain_and_score_entities`, threshold calibration, `CrossSystemMatcher` & switchboard detection, advisor-group parsing, financial identifiers, and registry lookups |
| `entity_standardizer/arrow.py` | Lazy-loaded 6-pillar Apache Arrow & Polars (16 functions: `standardize_arrow`/`polars`, `standardize_addresses_arrow`/`polars`, `standardize_companies_arrow`/`polars`, `standardize_persons_arrow`/`polars`, `standardize_emails_arrow`/`polars`, `standardize_urls_arrow`/`polars`, `standardize_socials_arrow`/`polars`, `standardize_contacts_arrow`/`polars`, plus `prepare_matching_arrow`/`polars`) and 15 DuckDB SQL UDFs (`register_duckdb_udfs`) |
| `entity_standardizer/cli.py`, `server.py`, `mcp/`, `workbench/` | 24-subcommand CLI (including `ui`), 29 stateless FastAPI routes (27 `/v1/*` + `/health` + `/ready`) + `/ui` Web Workbench (multi-format File Standardizer, Cross-System Matcher, Single-File Deduplicator, Live Inspector), and 25-tool MCP server |
| `entity_standardizer/address/` | USPS Pub 28 / UPU S42 address parser, offline rooftop geocoder, H3 spatial indexer, and delivery intelligence |
| `src/lib.rs`, `entity_standardizer/_native_dispatch.py` | Native Rust PyO3 extension (`_entity_standardizer_rs`) and pure-Python fallback dispatcher |
| `sdks/` | Parity-tested TypeScript/React (`sdks/typescript`), Go (`sdks/go`), and .NET (`sdks/dotnet`) client SDKs (29 methods across all 27 `/v1/*` endpoints + `/health` + `/ready`) |
| `tests/` | Full unit, contract, and regression test suite enforcing 100% line & branch coverage |

## Commands

```bash
ruff check .
pytest --cov --cov-report=term-missing
cargo test
```
