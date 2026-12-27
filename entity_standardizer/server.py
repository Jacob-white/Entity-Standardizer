"""FastAPI HTTP Microservice for Entity & Phone Standardizer."""

from __future__ import annotations

import hmac
import json
import math
import os
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from entity_standardizer import __version__
from entity_standardizer._native_dispatch import is_native_available
from entity_standardizer.address.autocomplete import autocomplete_address
from entity_standardizer.address.standardizer import standardize_address
from entity_standardizer.company import (
    compare_companies,
    deduplicate_companies,
    standardize_company,
)
from entity_standardizer.person import (
    compare_persons,
    deduplicate_persons,
    standardize_job_title,
    standardize_person,
)
from entity_standardizer.web import (
    compare_emails,
    compare_urls,
    standardize_email,
    standardize_social,
    standardize_url,
)
from entity_standardizer.audit import explain_phone
from entity_standardizer.batch import batch_standardize_phones
from entity_standardizer.dedup import (
    cluster_contact_records,
    compare_addresses,
    compare_phones,
    deduplicate_addresses,
    deduplicate_phones,
)
from entity_standardizer.joint import (
    batch_standardize_contacts,
    compare_contacts,
    standardize_contact,
)
from entity_standardizer.registry import CountryDialRegistry, get_dial_plan
from entity_standardizer.standardizer import standardize_phone
from entity_standardizer.workbench.router import (
    _require_safe_host,
    create_workbench_router,
    max_upload_bytes,
)


class PhoneStandardizeRequest(BaseModel):
    """Request payload for /v1/standardize."""

    phone: str = Field(..., description="Raw phone number string.")
    country: str | None = Field(default=None, description="Optional ISO country hint.")
    default_country: str = Field(default="US", description="Fallback ISO country code.")


class PhoneBatchRequest(BaseModel):
    """Request payload for /v1/batch."""

    phones: list[str] = Field(..., max_length=1000, description="List of raw phone strings.")
    default_country: str = Field(default="US", description="Fallback ISO country code.")


class PhoneCompareRequest(BaseModel):
    """Request payload for /v1/compare."""

    phone_a: str = Field(..., description="First phone number string.")
    phone_b: str = Field(..., description="Second phone number string.")
    country: str | None = Field(default=None, description="Optional ISO country hint.")
    fuzzy_threshold: float = Field(default=0.88, ge=0.0, le=1.0, allow_inf_nan=False, description="Fuzzy similarity threshold (0.0-1.0).")


class PhoneDeduplicateRequest(BaseModel):
    """Request payload for /v1/deduplicate."""

    phones: list[str] = Field(..., max_length=1000, description="List of raw phone strings to cluster.")
    country: str | None = Field(default=None, description="Optional ISO country hint.")
    fuzzy_threshold: float = Field(default=0.88, ge=0.0, le=1.0, allow_inf_nan=False, description="Fuzzy similarity threshold (0.0-1.0).")


class AddressStandardizeRequest(BaseModel):
    """Request payload for /v1/address."""

    street1: str | None = Field(default=None, description="Primary street line.")
    street2: str | None = Field(default=None, description="Secondary unit line.")
    city: str | None = Field(default=None, description="City or locality.")
    state: str | None = Field(default=None, description="State, province, or region.")
    postal_code: str | None = Field(default=None, description="ZIP or postal code.")
    country: str | None = Field(default=None, description="Optional ISO country code or name.")
    enable_geocoding: bool = Field(default=False, description="Enable offline spatial coordinate resolution.")
    explain: bool = Field(default=False, description="Include standardization explanation and field confidence.")


class AddressCompareRequest(BaseModel):
    """Request payload for /v1/address/compare."""

    address_a: str | dict[str, Any] = Field(..., description="First address string or dictionary.")
    address_b: str | dict[str, Any] = Field(..., description="Second address string or dictionary.")
    country: str | None = Field(default=None, description="Optional ISO country code or name.")
    fuzzy_threshold: float = Field(default=0.85, ge=0.0, le=1.0, allow_inf_nan=False, description="Fuzzy similarity threshold (0.0-1.0).")


class AddressDeduplicateRequest(BaseModel):
    """Request payload for /v1/address/deduplicate."""

    addresses: list[str | dict[str, Any]] = Field(
        ..., max_length=1000, description="List of raw address strings or dictionaries to cluster."
    )
    country: str | None = Field(default=None, description="Optional ISO country code or name.")
    fuzzy_threshold: float = Field(default=0.85, ge=0.0, le=1.0, allow_inf_nan=False, description="Fuzzy similarity threshold (0.0-1.0).")


class AddressAutocompleteRequest(BaseModel):
    """Request payload for /v1/address/autocomplete."""

    prefix: str = Field(..., description="Partial street or address prefix string.")
    city: str | None = Field(default=None, description="Optional city filter.")
    state: str | None = Field(default=None, description="Optional state filter.")
    postal_code: str | None = Field(default=None, description="Optional postal code filter.")
    max_results: int = Field(default=5, ge=1, le=50, description="Maximum number of suggestions to return.")


class CompanyStandardizeRequest(BaseModel):
    """Request payload for /v1/company."""

    name: str = Field(..., description="Raw organization or company name.")
    country: str | None = Field(default=None, description="Optional ISO country hint.")


class PersonStandardizeRequest(BaseModel):
    """Request payload for /v1/person."""

    name: str = Field(..., description="Raw person full name.")


class JobTitleStandardizeRequest(BaseModel):
    """Request payload for /v1/job-title."""

    title: str = Field(..., description="Raw job title string.")


class CompanyCompareRequest(BaseModel):
    """Request payload for /v1/company/compare."""

    company_a: str = Field(..., description="First organization or company name.")
    company_b: str = Field(..., description="Second organization or company name.")


class CompanyDeduplicateRequest(BaseModel):
    """Request payload for /v1/company/deduplicate."""

    companies: list[str] = Field(..., max_length=1000, description="List of raw company names to cluster.")
    country: str | None = Field(default=None, description="Optional ISO country hint.")
    fuzzy_threshold: float = Field(default=0.85, ge=0.0, le=1.0, allow_inf_nan=False, description="Fuzzy similarity threshold (0.0-1.0).")


class PersonCompareRequest(BaseModel):
    """Request payload for /v1/person/compare."""

    person_a: str = Field(..., description="First person full name.")
    person_b: str = Field(..., description="Second person full name.")


class PersonDeduplicateRequest(BaseModel):
    """Request payload for /v1/person/deduplicate."""

    persons: list[str] = Field(..., max_length=1000, description="List of raw person names to cluster.")
    fuzzy_threshold: float = Field(default=0.85, ge=0.0, le=1.0, allow_inf_nan=False, description="Fuzzy similarity threshold (0.0-1.0).")


class EmailStandardizeRequest(BaseModel):
    """Request payload for /v1/email."""

    email: str = Field(..., description="Raw email address string.")


class EmailCompareRequest(BaseModel):
    """Request payload for /v1/email/compare."""

    email_a: str = Field(..., description="First email address string.")
    email_b: str = Field(..., description="Second email address string.")


class UrlStandardizeRequest(BaseModel):
    """Request payload for /v1/url."""

    url: str = Field(..., description="Raw website URL string.")


class UrlCompareRequest(BaseModel):
    """Request payload for /v1/url/compare."""

    url_a: str = Field(..., description="First website URL string.")
    url_b: str = Field(..., description="Second website URL string.")


class SocialStandardizeRequest(BaseModel):
    """Request payload for /v1/social."""

    profile: str = Field(..., description="Raw social URL or @handle string.")
    platform: str | None = Field(default=None, description="Optional social platform hint.")


class ContactStandardizeRequest(BaseModel):
    """Request payload for /v1/contact (joint multi-pillar entity cross-healing)."""

    street1: str | None = Field(default=None, description="Primary street line.")
    street2: str | None = Field(default=None, description="Secondary unit line.")
    city: str | None = Field(default=None, description="City or locality.")
    state: str | None = Field(default=None, description="State, province, or region.")
    postal_code: str | None = Field(default=None, description="ZIP or postal code.")
    country: str | None = Field(default=None, description="Optional ISO country hint.")
    phone: str | None = Field(default=None, description="Raw phone number.")
    fax: str | None = Field(default=None, description="Optional raw fax number.")
    organization: str | None = Field(default=None, description="Optional raw company or organization name.")
    person_name: str | None = Field(default=None, description="Optional raw contact person full name.")
    job_title: str | None = Field(default=None, description="Optional raw contact job title.")
    email: str | None = Field(default=None, description="Optional raw contact email address.")
    website: str | None = Field(default=None, description="Optional raw contact website URL.")
    social: str | None = Field(default=None, description="Optional raw contact social URL or @handle.")
    default_country: str = Field(default="US", description="Fallback ISO country code.")


class ContactCompareRequest(BaseModel):
    """Request payload for /v1/contact/compare."""

    contact_a: dict[str, Any] = Field(..., description="First raw contact/entity dictionary.")
    contact_b: dict[str, Any] = Field(..., description="Second raw contact/entity dictionary.")
    default_country: str = Field(default="US", description="Fallback ISO country code.")


class ContactClusterRequest(BaseModel):
    """Request payload for /v1/contact/cluster."""

    records: list[dict[str, Any]] = Field(..., max_length=1000, description="List of raw contact dictionaries to cluster.")
    default_country: str = Field(default="US", description="Fallback ISO country code.")


class ContactBatchRequest(BaseModel):
    """Request payload for /v1/contact/batch."""

    contacts: list[dict[str, Any]] = Field(..., max_length=1000, description="List of raw contact dictionaries to standardize.")
    default_country: str = Field(default="US", description="Fallback ISO country code.")


def _relative_request_path(request: Request) -> str:
    root_path = (request.scope.get("root_path") or "").rstrip("/")
    path = request.url.path
    if root_path and path.startswith(root_path + "/"):
        return path[len(root_path) :]
    return request.scope.get("path") or path


def _verify_api_key(request: Request) -> None:
    """Enforce optional API key authentication on /v1/* and /ui/api/* endpoints when ENTITY_STANDARDIZER_API_KEYS is set."""
    raw_keys = os.environ.get("ENTITY_STANDARDIZER_API_KEYS", "").strip()
    valid_keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
    rel_path = _relative_request_path(request)
    if not valid_keys or not (rel_path.startswith("/v1/") or rel_path.startswith("/ui/api/")):
        return
    api_key = request.headers.get("X-API-Key", "").strip()
    if not api_key:
        auth = request.headers.get("Authorization", "").strip()
        if auth.lower().startswith("bearer "):
            api_key = auth[7:].strip()
    if not any(hmac.compare_digest(api_key, k) for k in valid_keys):
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


def _is_cross_origin_request(request: Request) -> bool:
    if request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
        return True
    origin = request.headers.get("origin", "").strip()
    if origin:
        if origin.lower() == "null":
            return True
        parsed = urlsplit(origin)
        req_host = request.headers.get("host", "").strip().lower()
        if not parsed.netloc or (req_host and parsed.netloc.lower() != req_host):
            return True
    return False


def max_json_bytes() -> int:
    """Return the non-upload request body limit in bytes (ENTITY_STANDARDIZER_MAX_JSON_MB, default 32)."""
    raw = os.environ.get("ENTITY_STANDARDIZER_MAX_JSON_MB", "32")
    try:
        mb = float(raw)
    except ValueError:
        return 32 * 1024 * 1024
    if not math.isfinite(mb) or mb < 0:
        return 32 * 1024 * 1024
    return int(mb * 1024 * 1024)


class _SecurityAndUploadLimitMiddleware:
    """ASGI middleware enforcing host guard -> API key auth -> CSRF origin -> upload/JSON size cap."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        rel_path = _relative_request_path(request)

        try:
            if rel_path == "/ui" or rel_path.startswith("/ui/"):
                _require_safe_host(request)
            _verify_api_key(request)
        except HTTPException as exc:
            resp = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
            await resp(scope, receive, send)
            return

        if (
            rel_path.startswith("/ui/api/")
            and request.method.upper() not in ("GET", "HEAD", "OPTIONS")
            and _is_cross_origin_request(request)
        ):
            resp = JSONResponse({"detail": "Cross-origin request rejected."}, status_code=403)
            await resp(scope, receive, send)
            return

        if rel_path == "/ui/api/upload" and request.method.upper() == "POST":
            limit = max_upload_bytes() + 1_048_576
            detail = "Uploaded file exceeds maximum allowed size."
        elif request.method.upper() in ("POST", "PUT", "PATCH"):
            limit = max_json_bytes()
            detail = "Request payload exceeds maximum allowed size."
        else:
            await self.app(scope, receive, send)
            return

        declared = request.headers.get("content-length", "").strip()
        if declared.isascii() and declared.isdigit() and int(declared) > limit:
            resp = JSONResponse({"detail": detail}, status_code=413)
            await resp(scope, receive, send)
            return

        received = 0

        async def _limited_receive() -> dict[str, Any]:
            nonlocal received
            msg = await receive()
            received += len(msg.get("body") or b"")
            if received > limit:
                raise HTTPException(status_code=413, detail=detail)
            return msg

        await self.app(scope, _limited_receive, send)


def _sanitize_json_value(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return value.encode("utf-8", errors="replace").decode("utf-8")
        return value
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(v) for v in value]
    return value


class _SafeJSONResponse(JSONResponse):
    """JSONResponse subclass that coerces non-finite floats (NaN/Inf) to null."""

    def render(self, content: Any) -> bytes:
        return json.dumps(
            _sanitize_json_value(content),
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        ).encode("utf-8")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    app = FastAPI(
        title="Entity Standardizer API",
        version=__version__,
        description="Universal multi-national entity, address, phone, company, person, and web standardization service.",
        default_response_class=_SafeJSONResponse,
    )
    app.add_middleware(_SecurityAndUploadLimitMiddleware)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/ready")
    def ready() -> dict[str, Any]:
        return {
            "status": "ready",
            "version": __version__,
            "native_available": is_native_available(),
        }

    @app.post("/v1/standardize")
    def standardize_endpoint(req: PhoneStandardizeRequest) -> dict[str, Any]:
        res = standardize_phone(
            req.phone,
            country=req.country,
            default_country=req.default_country,
        )
        return res.to_dict()

    @app.post("/v1/explain")
    def explain_endpoint(req: PhoneStandardizeRequest) -> dict[str, Any]:
        return explain_phone(
            req.phone,
            country=req.country,
            default_country=req.default_country,
        )

    @app.post("/v1/compare")
    def compare_endpoint(req: PhoneCompareRequest) -> dict[str, Any]:
        res = compare_phones(
            req.phone_a,
            req.phone_b,
            country=req.country,
            fuzzy_threshold=req.fuzzy_threshold,
        )
        return res.to_dict()

    @app.post("/v1/deduplicate")
    def deduplicate_endpoint(req: PhoneDeduplicateRequest) -> dict[str, Any]:
        clusters = deduplicate_phones(
            req.phones,
            country=req.country,
            fuzzy_threshold=req.fuzzy_threshold,
        )
        return {
            "cluster_count": len(clusters),
            "clusters": [c.to_dict() for c in clusters],
        }

    @app.post("/v1/batch")
    def batch_endpoint(req: PhoneBatchRequest) -> dict[str, Any]:
        results = batch_standardize_phones(req.phones, default_country=req.default_country)
        return {
            "count": len(results),
            "results": [r.to_dict() for r in results],
        }

    @app.get("/v1/countries/{identifier}")
    def country_endpoint(identifier: str) -> dict[str, Any]:
        plan = get_dial_plan(identifier)
        if plan is None:
            raise HTTPException(status_code=404, detail=f"Country '{identifier}' not found")
        return plan.to_dict()

    @app.get("/v1/countries")
    def list_countries_endpoint() -> dict[str, Any]:
        plans = CountryDialRegistry.all_plans()
        return {
            "count": len(plans),
            "countries": [p.to_dict() for p in plans],
        }

    @app.post("/v1/address")
    def address_endpoint(req: AddressStandardizeRequest) -> dict[str, Any]:
        try:
            res = standardize_address(
                street1=req.street1,
                street2=req.street2,
                city=req.city,
                state=req.state,
                postal_code=req.postal_code,
                country=req.country,
                allow_locality=True,
                enable_geocoding=req.enable_geocoding,
                explain=req.explain,
            )
        except ImportError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return res.to_dict()

    @app.post("/v1/address/compare")
    def address_compare_endpoint(req: AddressCompareRequest) -> dict[str, Any]:
        return compare_addresses(
            req.address_a,
            req.address_b,
            country=req.country,
            fuzzy_threshold=req.fuzzy_threshold,
        ).to_dict()

    @app.post("/v1/address/deduplicate")
    def address_deduplicate_endpoint(req: AddressDeduplicateRequest) -> dict[str, Any]:
        clusters = deduplicate_addresses(
            req.addresses,
            country=req.country,
            fuzzy_threshold=req.fuzzy_threshold,
        )
        return {
            "cluster_count": len(clusters),
            "clusters": [c.to_dict() for c in clusters],
        }

    @app.post("/v1/address/autocomplete")
    def address_autocomplete_endpoint(req: AddressAutocompleteRequest) -> dict[str, Any]:
        suggestions = autocomplete_address(
            prefix=req.prefix,
            city=req.city,
            state=req.state,
            postal_code=req.postal_code,
            max_results=req.max_results,
        )
        return {
            "count": len(suggestions),
            "suggestions": [s.to_dict() for s in suggestions],
        }

    @app.post("/v1/company")
    def company_endpoint(req: CompanyStandardizeRequest) -> dict[str, Any]:
        return standardize_company(req.name, country=req.country).to_dict()

    @app.post("/v1/company/compare")
    def company_compare_endpoint(req: CompanyCompareRequest) -> dict[str, Any]:
        return compare_companies(req.company_a, req.company_b).to_dict()

    @app.post("/v1/company/deduplicate")
    def company_deduplicate_endpoint(req: CompanyDeduplicateRequest) -> dict[str, Any]:
        clusters = deduplicate_companies(
            req.companies,
            country=req.country,
            fuzzy_threshold=req.fuzzy_threshold,
        )
        return {
            "cluster_count": len(clusters),
            "clusters": [c.to_dict() for c in clusters],
        }

    @app.post("/v1/person")
    def person_endpoint(req: PersonStandardizeRequest) -> dict[str, Any]:
        return standardize_person(req.name).to_dict()

    @app.post("/v1/person/compare")
    def person_compare_endpoint(req: PersonCompareRequest) -> dict[str, Any]:
        return compare_persons(req.person_a, req.person_b).to_dict()

    @app.post("/v1/person/deduplicate")
    def person_deduplicate_endpoint(req: PersonDeduplicateRequest) -> dict[str, Any]:
        clusters = deduplicate_persons(
            req.persons,
            fuzzy_threshold=req.fuzzy_threshold,
        )
        return {
            "cluster_count": len(clusters),
            "clusters": [c.to_dict() for c in clusters],
        }

    @app.post("/v1/job-title")
    def job_title_endpoint(req: JobTitleStandardizeRequest) -> dict[str, Any]:
        return standardize_job_title(req.title).to_dict()

    @app.post("/v1/email")
    def email_endpoint(req: EmailStandardizeRequest) -> dict[str, Any]:
        return standardize_email(req.email).to_dict()

    @app.post("/v1/email/compare")
    def email_compare_endpoint(req: EmailCompareRequest) -> dict[str, Any]:
        return compare_emails(req.email_a, req.email_b).to_dict()

    @app.post("/v1/url")
    def url_endpoint(req: UrlStandardizeRequest) -> dict[str, Any]:
        return standardize_url(req.url).to_dict()

    @app.post("/v1/url/compare")
    def url_compare_endpoint(req: UrlCompareRequest) -> dict[str, Any]:
        return compare_urls(req.url_a, req.url_b).to_dict()

    @app.post("/v1/social")
    def social_endpoint(req: SocialStandardizeRequest) -> dict[str, Any]:
        return standardize_social(req.profile, platform=req.platform).to_dict()

    @app.post("/v1/contact")
    def contact_endpoint(req: ContactStandardizeRequest) -> dict[str, Any]:
        res = standardize_contact(
            street1=req.street1,
            street2=req.street2,
            city=req.city,
            state=req.state,
            postal_code=req.postal_code,
            country=req.country,
            phone=req.phone,
            fax=req.fax,
            organization=req.organization,
            person_name=req.person_name,
            job_title=req.job_title,
            email=req.email,
            website=req.website,
            social=req.social,
            default_country=req.default_country,
        )
        return res.to_dict()

    @app.post("/v1/contact/compare")
    def contact_compare_endpoint(req: ContactCompareRequest) -> dict[str, Any]:
        return compare_contacts(
            req.contact_a,
            req.contact_b,
            default_country=req.default_country,
        ).to_dict()

    @app.post("/v1/contact/cluster")
    def contact_cluster_endpoint(req: ContactClusterRequest) -> dict[str, Any]:
        clusters = cluster_contact_records(
            req.records,
            default_country=req.default_country,
        )
        return {
            "cluster_count": len(clusters),
            "clusters": [c.to_dict() for c in clusters],
        }

    @app.post("/v1/contact/batch")
    def contact_batch_endpoint(req: ContactBatchRequest) -> dict[str, Any]:
        results = batch_standardize_contacts(
            req.contacts,
            default_country=req.default_country,
        )
        return {
            "count": len(results),
            "results": [r.to_dict() for r in results],
        }

    app.include_router(create_workbench_router())
    return app


app = create_app()
