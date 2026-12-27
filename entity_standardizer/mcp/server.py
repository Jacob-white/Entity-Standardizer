"""JSON-RPC 2.0 Model Context Protocol (MCP) stdio handler for Entity & Phone Standardizer."""

from __future__ import annotations

import json
import math
import sys
from typing import Any

from entity_standardizer import __version__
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
from entity_standardizer.dedup import (
    cluster_contact_records,
    compare_addresses,
    compare_phones,
    deduplicate_addresses,
    deduplicate_phones,
)
from entity_standardizer.joint import compare_contacts, standardize_contact
from entity_standardizer.registry import get_dial_plan
from entity_standardizer.standardizer import mask_phone, standardize_phone

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "standardize_phone",
        "description": "Parse, normalize, validate, and format a telephone number into E.164, National, International, and RFC 3966.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone": {"type": "string"},
                "country": {"type": "string"},
                "default_country": {"type": "string", "default": "US"},
            },
            "required": ["phone"],
        },
    },
    {
        "name": "lookup_country_dial_plan",
        "description": "Retrieve ITU-T E.164 calling code, trunk prefix, and NSN lengths for any of the 249 ISO-3166-1 countries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "identifier": {"type": "string"},
            },
            "required": ["identifier"],
        },
    },
    {
        "name": "mask_phone",
        "description": "Mask a phone number using partial (+1******2671), partial_phone, last4, redact, null, hash, sha256, or md5 strategies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone": {"type": "string"},
                "strategy": {
                    "type": "string",
                    "enum": ["partial", "partial_phone", "last4", "redact", "null", "hash", "sha256", "md5"],
                    "default": "partial",
                },
                "country": {"type": "string"},
                "default_country": {"type": "string", "default": "US"},
            },
            "required": ["phone"],
        },
    },
    {
        "name": "explain_phone",
        "description": "Return a diagnostic and geographic intelligence report (locality, timezones, carrier MNO, TCPA calling window) for a phone number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone": {"type": "string"},
                "country": {"type": "string"},
                "default_country": {"type": "string", "default": "US"},
            },
            "required": ["phone"],
        },
    },
    {
        "name": "compare_phones",
        "description": "Compare two telephone numbers using E.164 equivalence, extension awareness, and keypad/transposition edit distance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone_a": {"type": "string"},
                "phone_b": {"type": "string"},
                "country": {"type": "string"},
                "fuzzy_threshold": {"type": "number", "default": 0.88},
            },
            "required": ["phone_a", "phone_b"],
        },
    },
    {
        "name": "deduplicate_phones",
        "description": "Cluster and deduplicate a list of telephone numbers into Golden Phone Records.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phones": {"type": "array", "items": {"type": "string"}},
                "country": {"type": "string"},
                "fuzzy_threshold": {"type": "number", "default": 0.88},
            },
            "required": ["phones"],
        },
    },
    {
        "name": "standardize_address",
        "description": "Parse, normalize, validate, and format a US or international physical/mailing address.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "street1": {"type": "string"},
                "street2": {"type": "string"},
                "city": {"type": "string"},
                "state": {"type": "string"},
                "postal_code": {"type": "string"},
                "country": {"type": "string"},
                "enable_geocoding": {"type": "boolean", "default": False},
                "explain": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "compare_addresses",
        "description": "Compare two physical/mailing addresses across exact address_key, street/postal/city keys, phonetic key, and fuzzy similarity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "address_a": {"type": ["string", "object"]},
                "address_b": {"type": ["string", "object"]},
                "country": {"type": "string"},
                "fuzzy_threshold": {"type": "number", "default": 0.85},
            },
            "required": ["address_a", "address_b"],
        },
    },
    {
        "name": "deduplicate_addresses",
        "description": "Cluster and deduplicate physical/mailing addresses into Golden Address Records.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "addresses": {"type": "array", "items": {"type": ["string", "object"]}},
                "country": {"type": "string"},
                "fuzzy_threshold": {"type": "number", "default": 0.85},
            },
            "required": ["addresses"],
        },
    },
    {
        "name": "autocomplete_address",
        "description": "Suggest canonical address completions for a partial street address prefix.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prefix": {"type": "string"},
                "city": {"type": "string"},
                "state": {"type": "string"},
                "postal_code": {"type": "string"},
                "max_results": {"type": "integer", "default": 5},
            },
            "required": ["prefix"],
        },
    },
    {
        "name": "standardize_company",
        "description": "Standardize an organization or company name (ISO 20275 legal suffixes, DBA/FKA, branch unit, and keys).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "country": {"type": "string"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "standardize_person",
        "description": "Parse and standardize a person full name (salutation, nickname, Last-First un-inversion, root name, credentials).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "standardize_job_title",
        "description": "Normalize a job title, expanding abbreviations and classifying seniority_level, department, and is_executive.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
            },
            "required": ["title"],
        },
    },
    {
        "name": "compare_companies",
        "description": "Compare two company names across exact company_key, base_name, DBA/FKA aliases, brand_stem, and phonetic keys.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "company_a": {"type": "string"},
                "company_b": {"type": "string"},
            },
            "required": ["company_a", "company_b"],
        },
    },
    {
        "name": "deduplicate_companies",
        "description": "Cluster and deduplicate company names into Golden Company Records.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "companies": {"type": "array", "items": {"type": "string"}},
                "country": {"type": "string"},
                "fuzzy_threshold": {"type": "number", "default": 0.85},
            },
            "required": ["companies"],
        },
    },
    {
        "name": "compare_persons",
        "description": "Compare two person names across exact person_key, nickname root_first_name, first initial, and phonetic keys.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "person_a": {"type": "string"},
                "person_b": {"type": "string"},
            },
            "required": ["person_a", "person_b"],
        },
    },
    {
        "name": "deduplicate_persons",
        "description": "Cluster and deduplicate person names into Golden Person Records.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "persons": {"type": "array", "items": {"type": "string"}},
                "fuzzy_threshold": {"type": "number", "default": 0.85},
            },
            "required": ["persons"],
        },
    },
    {
        "name": "standardize_email",
        "description": "Standardize an email address (RFC 5321/5322, IDNA, subaddress, Gmail dot canonicalization, domain typo healing).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "email": {"type": "string"},
            },
            "required": ["email"],
        },
    },
    {
        "name": "compare_emails",
        "description": "Compare two email addresses across exact canonical email, subaddress-stripped base email, domain match, and typo similarity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "email_a": {"type": "string"},
                "email_b": {"type": "string"},
            },
            "required": ["email_a", "email_b"],
        },
    },
    {
        "name": "standardize_url",
        "description": "Standardize a website URL (HTTPS upgrade, www/tracking parameter removal, eTLD+1 registrable domain).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "compare_urls",
        "description": "Compare two website URLs across exact canonical URL, registrable domain, host match, and fuzzy similarity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url_a": {"type": "string"},
                "url_b": {"type": "string"},
            },
            "required": ["url_a", "url_b"],
        },
    },
    {
        "name": "standardize_social",
        "description": "Standardize a social profile URL or @handle (LinkedIn, X/Twitter, GitHub, Instagram, Facebook, YouTube).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string"},
                "platform": {"type": "string"},
            },
            "required": ["profile"],
        },
    },
    {
        "name": "standardize_contact",
        "description": "Jointly standardize an entity's address, phone, organization, person, title, and web pillars with cross-healing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "street1": {"type": "string"},
                "street2": {"type": "string"},
                "city": {"type": "string"},
                "state": {"type": "string"},
                "postal_code": {"type": "string"},
                "country": {"type": "string"},
                "phone": {"type": "string"},
                "fax": {"type": "string"},
                "organization": {"type": "string"},
                "person_name": {"type": "string"},
                "job_title": {"type": "string"},
                "email": {"type": "string"},
                "website": {"type": "string"},
                "social": {"type": "string"},
                "default_country": {"type": "string", "default": "US"},
            },
        },
    },
    {
        "name": "compare_contacts",
        "description": "Compare two multi-pillar contact/entity records across organization, person, phone, email, website, and address.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contact_a": {"type": "object"},
                "contact_b": {"type": "object"},
                "default_country": {"type": "string", "default": "US"},
            },
            "required": ["contact_a", "contact_b"],
        },
    },
    {
        "name": "cluster_contact_records",
        "description": "Cluster multi-pillar contact records into Golden Entity Clusters with survivorship selection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "records": {"type": "array", "items": {"type": "object"}},
                "default_country": {"type": "string", "default": "US"},
            },
            "required": ["records"],
        },
    },
]


_UNKNOWN_TOOL = object()


def _json_dumps(payload: Any) -> str:
    return json.dumps(payload, allow_nan=False)


def _valid_req_id(val: Any) -> bool:
    return val is None or (
        not isinstance(val, bool)
        and isinstance(val, (str, int, float))
        and (not isinstance(val, float) or math.isfinite(val))
    )


def _safe_float(val: Any, default: float, name: str) -> float:
    if val is None:
        return default
    if isinstance(val, bool):
        raise ValueError(f"{name} must be a finite number")
    out = float(val)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite")
    return out


def _safe_int(val: Any, default: int, name: str) -> int:
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be an integer")
    return val


def _safe_list(val: Any, name: str) -> list[Any]:
    if val is None:
        return []
    if not isinstance(val, list):
        raise ValueError(f"{name} must be a list")
    return val


def _safe_dict(val: Any, name: str) -> dict[str, Any]:
    if val is None:
        return {}
    if not isinstance(val, dict):
        raise ValueError(f"{name} must be an object")
    return val


def _dispatch_tool_call(tool_name: Any, args: dict[str, Any]) -> Any:
    if tool_name == "standardize_phone":
        return standardize_phone(
            args.get("phone"),
            country=args.get("country"),
            default_country=args.get("default_country", "US"),
        ).to_dict()
    if tool_name == "lookup_country_dial_plan":
        ident = args.get("identifier")
        if isinstance(ident, bool) or not isinstance(ident, (str, int)):
            raise ValueError("identifier must be a string or integer")
        plan = get_dial_plan(str(ident))
        return plan.to_dict() if plan else {"error": "Country not found"}
    if tool_name == "mask_phone":
        strategy = "partial" if args.get("strategy") is None else str(args.get("strategy"))
        return {
            "masked": mask_phone(
                args.get("phone"),
                strategy=strategy,
                country=args.get("country"),
                default_country=str(args.get("default_country") or "US"),
            )
        }
    if tool_name == "explain_phone":
        return explain_phone(
            args.get("phone"),
            country=args.get("country"),
            default_country=args.get("default_country", "US"),
        )
    if tool_name == "compare_phones":
        return compare_phones(
            args.get("phone_a", ""),
            args.get("phone_b", ""),
            country=args.get("country"),
            fuzzy_threshold=_safe_float(args.get("fuzzy_threshold"), 0.88, "fuzzy_threshold"),
        ).to_dict()
    if tool_name == "deduplicate_phones":
        clusters = deduplicate_phones(
            _safe_list(args.get("phones"), "phones"),
            country=args.get("country"),
            fuzzy_threshold=_safe_float(args.get("fuzzy_threshold"), 0.88, "fuzzy_threshold"),
        )
        return [c.to_dict() for c in clusters]
    if tool_name == "standardize_address":
        return standardize_address(
            street1=args.get("street1"),
            street2=args.get("street2"),
            city=args.get("city"),
            state=args.get("state"),
            postal_code=args.get("postal_code"),
            country=args.get("country"),
            allow_locality=True,
            enable_geocoding=bool(args.get("enable_geocoding", False)),
            explain=bool(args.get("explain", False)),
        ).to_dict()
    if tool_name == "compare_addresses":
        return compare_addresses(
            args.get("address_a", ""),
            args.get("address_b", ""),
            country=args.get("country"),
            fuzzy_threshold=_safe_float(args.get("fuzzy_threshold"), 0.85, "fuzzy_threshold"),
        ).to_dict()
    if tool_name == "deduplicate_addresses":
        addr_clusters = deduplicate_addresses(
            _safe_list(args.get("addresses"), "addresses"),
            country=args.get("country"),
            fuzzy_threshold=_safe_float(args.get("fuzzy_threshold"), 0.85, "fuzzy_threshold"),
        )
        return [c.to_dict() for c in addr_clusters]
    if tool_name == "autocomplete_address":
        prefix = "" if args.get("prefix") is None else str(args.get("prefix"))
        suggestions = autocomplete_address(
            prefix=prefix,
            city=args.get("city"),
            state=args.get("state"),
            postal_code=args.get("postal_code"),
            max_results=_safe_int(args.get("max_results"), 5, "max_results"),
        )
        return [s.to_dict() for s in suggestions]
    if tool_name == "standardize_company":
        return standardize_company(args.get("name"), country=args.get("country")).to_dict()
    if tool_name == "standardize_person":
        return standardize_person(args.get("name")).to_dict()
    if tool_name == "standardize_job_title":
        return standardize_job_title(args.get("title")).to_dict()
    if tool_name == "compare_companies":
        return compare_companies(args.get("company_a"), args.get("company_b")).to_dict()
    if tool_name == "deduplicate_companies":
        comp_clusters = deduplicate_companies(
            _safe_list(args.get("companies"), "companies"),
            country=args.get("country"),
            fuzzy_threshold=_safe_float(args.get("fuzzy_threshold"), 0.85, "fuzzy_threshold"),
        )
        return [c.to_dict() for c in comp_clusters]
    if tool_name == "compare_persons":
        return compare_persons(args.get("person_a"), args.get("person_b")).to_dict()
    if tool_name == "deduplicate_persons":
        per_clusters = deduplicate_persons(
            _safe_list(args.get("persons"), "persons"),
            fuzzy_threshold=_safe_float(args.get("fuzzy_threshold"), 0.85, "fuzzy_threshold"),
        )
        return [c.to_dict() for c in per_clusters]
    if tool_name == "standardize_email":
        return standardize_email(args.get("email")).to_dict()
    if tool_name == "compare_emails":
        return compare_emails(args.get("email_a"), args.get("email_b")).to_dict()
    if tool_name == "standardize_url":
        return standardize_url(args.get("url")).to_dict()
    if tool_name == "compare_urls":
        return compare_urls(args.get("url_a"), args.get("url_b")).to_dict()
    if tool_name == "standardize_social":
        return standardize_social(args.get("profile"), platform=args.get("platform")).to_dict()
    if tool_name == "standardize_contact":
        return standardize_contact(
            street1=args.get("street1"),
            street2=args.get("street2"),
            city=args.get("city"),
            state=args.get("state"),
            postal_code=args.get("postal_code"),
            country=args.get("country"),
            phone=args.get("phone"),
            fax=args.get("fax"),
            organization=args.get("organization"),
            person_name=args.get("person_name"),
            job_title=args.get("job_title"),
            email=args.get("email"),
            website=args.get("website"),
            social=args.get("social"),
            default_country=args.get("default_country", "US"),
        ).to_dict()
    if tool_name == "compare_contacts":
        return compare_contacts(
            _safe_dict(args.get("contact_a"), "contact_a"),
            _safe_dict(args.get("contact_b"), "contact_b"),
            default_country=args.get("default_country", "US"),
        ).to_dict()
    if tool_name == "cluster_contact_records":
        raw_records = [_safe_dict(r, "records[]") for r in _safe_list(args.get("records"), "records")]
        ent_clusters = cluster_contact_records(
            raw_records,
            default_country=args.get("default_country", "US"),
        )
        return [c.to_dict() for c in ent_clusters]
    return _UNKNOWN_TOOL


def handle_mcp_request(request: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 MCP request and return the response dictionary, or None for notifications."""
    if not isinstance(request, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
        }
    req_id = request.get("id")
    safe_id = req_id if _valid_req_id(req_id) else None
    if "jsonrpc" in request and request["jsonrpc"] != "2.0":
        return {
            "jsonrpc": "2.0",
            "id": safe_id,
            "error": {"code": -32600, "message": "Invalid Request: jsonrpc must be '2.0'"},
        }

    method = request.get("method", "")
    if "id" not in request or (isinstance(method, str) and method.startswith("notifications/")):
        return None
    if not _valid_req_id(req_id):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: invalid id"},
        }

    raw_params = request.get("params")
    if raw_params is None:
        params: dict[str, Any] = {}
    elif isinstance(raw_params, dict):
        params = raw_params
    else:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request: params must be an object"},
        }

    if method == "ping":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {},
        }

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "entity-standardizer-mcp", "version": __version__},
                "capabilities": {"tools": {}},
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": MCP_TOOLS},
        }

    if method == "tools/call":
        tool_name = params.get("name")
        raw_args = params.get("arguments")
        if raw_args is None:
            args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: arguments must be an object"},
            }
        try:
            payload = _dispatch_tool_call(tool_name, args)
            if payload is _UNKNOWN_TOOL:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": _json_dumps(payload)}]},
            }
        except (TypeError, ValueError, OverflowError, ImportError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": f"Invalid params: {exc}"},
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> int:
    """Run the stdio JSON-RPC MCP server loop."""
    def _reject_constant(token: str) -> Any:
        raise ValueError(f"Invalid JSON constant: {token}")

    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            req = json.loads(stripped, parse_constant=_reject_constant)
        except (json.JSONDecodeError, ValueError) as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(_json_dumps(err_resp) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(req, dict):
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
            }
            sys.stdout.write(_json_dumps(err_resp) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_mcp_request(req)
        if resp is not None:
            sys.stdout.write(_json_dumps(resp) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
