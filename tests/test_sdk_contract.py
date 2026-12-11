"""SDK Contract Verification Tests across TypeScript, Go, and .NET Client Models."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from entity_standardizer.models import CountryDialPlan, StandardizedPhone
from entity_standardizer.server import PhoneBatchRequest, PhoneStandardizeRequest

SDKS_DIR = Path(__file__).resolve().parent.parent / "sdks"


def _ts_interface_fields(interface_name: str) -> set[str]:
    text = (SDKS_DIR / "typescript" / "src" / "types.ts").read_text(encoding="utf-8")
    match = re.search(rf"export interface {interface_name}\s*\{{([^}}]+)\}}", text)
    assert match is not None, f"Missing TypeScript interface {interface_name}"
    return set(re.findall(r"^\s*([a-zA-Z0-9_]+)\??:", match.group(1), re.MULTILINE))


def _go_struct_fields(struct_name: str) -> set[str]:
    text = (SDKS_DIR / "go" / "models.go").read_text(encoding="utf-8")
    match = re.search(rf"type {struct_name} struct\s*\{{([^}}]+)\}}", text)
    assert match is not None, f"Missing Go struct {struct_name}"
    return {tag.split(",")[0] for tag in re.findall(r'`json:"([^"]+)"`', match.group(1))}


def _extract_block(text: str, header_pattern: str) -> str:
    match = re.search(header_pattern, text)
    assert match is not None, f"Missing declaration matching {header_pattern}"
    idx = text.index("{", match.start())
    depth = 0
    start = idx
    while idx < len(text):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
        idx += 1
    raise AssertionError(f"Unbalanced braces for {header_pattern}")


def _dotnet_class_fields(class_name: str) -> set[str]:
    text = (SDKS_DIR / "dotnet" / "Models.cs").read_text(encoding="utf-8")
    body = _extract_block(text, rf"public sealed class {class_name}\b")
    return set(re.findall(r'\[JsonPropertyName\("([^"]+)"\)\]', body))


def test_sdk_models_match_python_contracts() -> None:
    from entity_standardizer.address import autocomplete_address, standardize_address
    from entity_standardizer.company import (
        CompanyCluster,
        CompanyComparisonResult,
        StandardizedCompany,
    )
    from entity_standardizer.person import (
        PersonCluster,
        PersonComparisonResult,
        StandardizedJobTitle,
        StandardizedPerson,
    )
    from entity_standardizer.web import (
        EmailComparisonResult,
        StandardizedEmail,
        StandardizedSocial,
        StandardizedUrl,
        UrlComparisonResult,
    )
    from entity_standardizer.audit import explain_phone
    from entity_standardizer.dedup import (
        AddressCluster,
        AddressComparisonResult,
        ContactCluster,
        PhoneCluster,
        PhoneComparisonResult,
    )
    from entity_standardizer.joint import ContactComparisonResult, StandardizedContact
    from entity_standardizer.server import (
        AddressAutocompleteRequest,
        AddressCompareRequest,
        AddressDeduplicateRequest,
        AddressStandardizeRequest,
        CompanyCompareRequest,
        CompanyDeduplicateRequest,
        CompanyStandardizeRequest,
        ContactBatchRequest,
        ContactClusterRequest,
        ContactCompareRequest,
        ContactStandardizeRequest,
        EmailCompareRequest,
        EmailStandardizeRequest,
        JobTitleStandardizeRequest,
        PersonCompareRequest,
        PersonDeduplicateRequest,
        PersonStandardizeRequest,
        PhoneCompareRequest,
        PhoneDeduplicateRequest,
        SocialStandardizeRequest,
        UrlCompareRequest,
        UrlStandardizeRequest,
    )

    expected_phone_fields = {f.name for f in dataclasses.fields(StandardizedPhone)}
    expected_plan_fields = {f.name for f in dataclasses.fields(CountryDialPlan)}
    expected_cmp_fields = {f.name for f in dataclasses.fields(PhoneComparisonResult)}
    expected_cluster_fields = {f.name for f in dataclasses.fields(PhoneCluster)}
    expected_addr_cmp_fields = {f.name for f in dataclasses.fields(AddressComparisonResult)}
    expected_addr_cluster_fields = {f.name for f in dataclasses.fields(AddressCluster)}
    expected_auto_sug_fields = set(autocomplete_address("100 WALL")[0].to_dict().keys())
    expected_company_fields = {f.name for f in dataclasses.fields(StandardizedCompany)}
    expected_company_cmp_fields = {f.name for f in dataclasses.fields(CompanyComparisonResult)}
    expected_company_cluster_fields = {f.name for f in dataclasses.fields(CompanyCluster)}
    expected_person_fields = {f.name for f in dataclasses.fields(StandardizedPerson)}
    expected_person_cmp_fields = {f.name for f in dataclasses.fields(PersonComparisonResult)}
    expected_person_cluster_fields = {f.name for f in dataclasses.fields(PersonCluster)}
    expected_title_fields = {f.name for f in dataclasses.fields(StandardizedJobTitle)}
    expected_email_fields = {f.name for f in dataclasses.fields(StandardizedEmail)}
    expected_email_cmp_fields = {f.name for f in dataclasses.fields(EmailComparisonResult)}
    expected_url_fields = {f.name for f in dataclasses.fields(StandardizedUrl)}
    expected_url_cmp_fields = {f.name for f in dataclasses.fields(UrlComparisonResult)}
    expected_social_fields = {f.name for f in dataclasses.fields(StandardizedSocial)}
    expected_contact_fields = {f.name for f in dataclasses.fields(StandardizedContact)}
    expected_contact_cmp_fields = {f.name for f in dataclasses.fields(ContactComparisonResult)}
    expected_contact_cluster_fields = {f.name for f in dataclasses.fields(ContactCluster)}
    expected_address_fields = set(
        standardize_address(
            street1="350 Fifth Ave",
            city="New York",
            state="NY",
            postal_code="10118",
            enable_geocoding=True,
            explain=True,
        )
        .to_dict()
        .keys()
    )
    expected_req_fields = set(PhoneStandardizeRequest.model_fields.keys())
    expected_batch_fields = set(PhoneBatchRequest.model_fields.keys())
    expected_cmp_req_fields = set(PhoneCompareRequest.model_fields.keys())
    expected_dedup_req_fields = set(PhoneDeduplicateRequest.model_fields.keys())
    expected_addr_req_fields = set(AddressStandardizeRequest.model_fields.keys())
    expected_addr_cmp_req_fields = set(AddressCompareRequest.model_fields.keys())
    expected_addr_dedup_req_fields = set(AddressDeduplicateRequest.model_fields.keys())
    expected_addr_auto_req_fields = set(AddressAutocompleteRequest.model_fields.keys())
    expected_comp_req_fields = set(CompanyStandardizeRequest.model_fields.keys())
    expected_comp_cmp_req_fields = set(CompanyCompareRequest.model_fields.keys())
    expected_comp_dedup_req_fields = set(CompanyDeduplicateRequest.model_fields.keys())
    expected_per_req_fields = set(PersonStandardizeRequest.model_fields.keys())
    expected_per_cmp_req_fields = set(PersonCompareRequest.model_fields.keys())
    expected_per_dedup_req_fields = set(PersonDeduplicateRequest.model_fields.keys())
    expected_title_req_fields = set(JobTitleStandardizeRequest.model_fields.keys())
    expected_email_req_fields = set(EmailStandardizeRequest.model_fields.keys())
    expected_email_cmp_req_fields = set(EmailCompareRequest.model_fields.keys())
    expected_url_req_fields = set(UrlStandardizeRequest.model_fields.keys())
    expected_url_cmp_req_fields = set(UrlCompareRequest.model_fields.keys())
    expected_soc_req_fields = set(SocialStandardizeRequest.model_fields.keys())
    expected_contact_req_fields = set(ContactStandardizeRequest.model_fields.keys())
    expected_contact_cmp_req_fields = set(ContactCompareRequest.model_fields.keys())
    expected_contact_cluster_req_fields = set(ContactClusterRequest.model_fields.keys())
    expected_contact_batch_req_fields = set(ContactBatchRequest.model_fields.keys())

    sample_explain = explain_phone("+1 (415) 555-2671")
    expected_explain_report_fields = set(sample_explain.keys())
    expected_intelligence_fields = set(sample_explain["intelligence"].keys())
    expected_explanation_fields = set(sample_explain["explanation"].keys())
    expected_ready_fields = {"status", "version", "native_available"}

    # TypeScript
    assert _ts_interface_fields("ReadyResponse") == expected_ready_fields
    assert _ts_interface_fields("StandardizedPhone") == expected_phone_fields
    assert _ts_interface_fields("StandardizedAddress") == expected_address_fields
    assert _ts_interface_fields("AddressComparisonResult") == expected_addr_cmp_fields
    assert _ts_interface_fields("AddressCluster") == expected_addr_cluster_fields
    assert _ts_interface_fields("AutocompleteSuggestion") == expected_auto_sug_fields
    assert _ts_interface_fields("StandardizedCompany") == expected_company_fields
    assert _ts_interface_fields("CompanyComparisonResult") == expected_company_cmp_fields
    assert _ts_interface_fields("CompanyCluster") == expected_company_cluster_fields
    assert _ts_interface_fields("StandardizedPerson") == expected_person_fields
    assert _ts_interface_fields("PersonComparisonResult") == expected_person_cmp_fields
    assert _ts_interface_fields("PersonCluster") == expected_person_cluster_fields
    assert _ts_interface_fields("StandardizedJobTitle") == expected_title_fields
    assert _ts_interface_fields("StandardizedEmail") == expected_email_fields
    assert _ts_interface_fields("EmailComparisonResult") == expected_email_cmp_fields
    assert _ts_interface_fields("StandardizedUrl") == expected_url_fields
    assert _ts_interface_fields("UrlComparisonResult") == expected_url_cmp_fields
    assert _ts_interface_fields("StandardizedSocial") == expected_social_fields
    assert _ts_interface_fields("StandardizedContact") == expected_contact_fields
    assert _ts_interface_fields("ContactComparisonResult") == expected_contact_cmp_fields
    assert _ts_interface_fields("ContactCluster") == expected_contact_cluster_fields
    assert _ts_interface_fields("CountryDialPlan") == expected_plan_fields
    assert _ts_interface_fields("PhoneComparisonResult") == expected_cmp_fields
    assert _ts_interface_fields("PhoneCluster") == expected_cluster_fields
    assert _ts_interface_fields("PhoneStandardizeRequest") == expected_req_fields
    assert _ts_interface_fields("PhoneBatchRequest") == expected_batch_fields
    assert _ts_interface_fields("PhoneCompareRequest") == expected_cmp_req_fields
    assert _ts_interface_fields("PhoneDeduplicateRequest") == expected_dedup_req_fields
    assert _ts_interface_fields("AddressStandardizeRequest") == expected_addr_req_fields
    assert _ts_interface_fields("AddressCompareRequest") == expected_addr_cmp_req_fields
    assert _ts_interface_fields("AddressDeduplicateRequest") == expected_addr_dedup_req_fields
    assert _ts_interface_fields("AddressAutocompleteRequest") == expected_addr_auto_req_fields
    assert _ts_interface_fields("CompanyStandardizeRequest") == expected_comp_req_fields
    assert _ts_interface_fields("CompanyCompareRequest") == expected_comp_cmp_req_fields
    assert _ts_interface_fields("CompanyDeduplicateRequest") == expected_comp_dedup_req_fields
    assert _ts_interface_fields("PersonStandardizeRequest") == expected_per_req_fields
    assert _ts_interface_fields("PersonCompareRequest") == expected_per_cmp_req_fields
    assert _ts_interface_fields("PersonDeduplicateRequest") == expected_per_dedup_req_fields
    assert _ts_interface_fields("JobTitleStandardizeRequest") == expected_title_req_fields
    assert _ts_interface_fields("EmailStandardizeRequest") == expected_email_req_fields
    assert _ts_interface_fields("EmailCompareRequest") == expected_email_cmp_req_fields
    assert _ts_interface_fields("UrlStandardizeRequest") == expected_url_req_fields
    assert _ts_interface_fields("UrlCompareRequest") == expected_url_cmp_req_fields
    assert _ts_interface_fields("SocialStandardizeRequest") == expected_soc_req_fields
    assert _ts_interface_fields("ContactStandardizeRequest") == expected_contact_req_fields
    assert _ts_interface_fields("ContactCompareRequest") == expected_contact_cmp_req_fields
    assert _ts_interface_fields("ContactClusterRequest") == expected_contact_cluster_req_fields
    assert _ts_interface_fields("ContactBatchRequest") == expected_contact_batch_req_fields
    assert _ts_interface_fields("PhoneExplainReport") == expected_explain_report_fields
    assert _ts_interface_fields("PhoneIntelligence") == expected_intelligence_fields
    assert _ts_interface_fields("PhoneExplanation") == expected_explanation_fields

    # Go
    assert _go_struct_fields("ReadyResponse") == expected_ready_fields
    assert _go_struct_fields("StandardizedPhone") == expected_phone_fields
    assert _go_struct_fields("StandardizedAddress") == expected_address_fields
    assert _go_struct_fields("AddressComparisonResult") == expected_addr_cmp_fields
    assert _go_struct_fields("AddressCluster") == expected_addr_cluster_fields
    assert _go_struct_fields("AutocompleteSuggestion") == expected_auto_sug_fields
    assert _go_struct_fields("StandardizedCompany") == expected_company_fields
    assert _go_struct_fields("CompanyComparisonResult") == expected_company_cmp_fields
    assert _go_struct_fields("CompanyCluster") == expected_company_cluster_fields
    assert _go_struct_fields("StandardizedPerson") == expected_person_fields
    assert _go_struct_fields("PersonComparisonResult") == expected_person_cmp_fields
    assert _go_struct_fields("PersonCluster") == expected_person_cluster_fields
    assert _go_struct_fields("StandardizedJobTitle") == expected_title_fields
    assert _go_struct_fields("StandardizedEmail") == expected_email_fields
    assert _go_struct_fields("EmailComparisonResult") == expected_email_cmp_fields
    assert _go_struct_fields("StandardizedUrl") == expected_url_fields
    assert _go_struct_fields("UrlComparisonResult") == expected_url_cmp_fields
    assert _go_struct_fields("StandardizedSocial") == expected_social_fields
    assert _go_struct_fields("StandardizedContact") == expected_contact_fields
    assert _go_struct_fields("ContactComparisonResult") == expected_contact_cmp_fields
    assert _go_struct_fields("ContactCluster") == expected_contact_cluster_fields
    assert _go_struct_fields("CountryDialPlan") == expected_plan_fields
    assert _go_struct_fields("PhoneComparisonResult") == expected_cmp_fields
    assert _go_struct_fields("PhoneCluster") == expected_cluster_fields
    assert _go_struct_fields("PhoneStandardizeRequest") == expected_req_fields
    assert _go_struct_fields("PhoneBatchRequest") == expected_batch_fields
    assert _go_struct_fields("PhoneCompareRequest") == expected_cmp_req_fields
    assert _go_struct_fields("PhoneDeduplicateRequest") == expected_dedup_req_fields
    assert _go_struct_fields("AddressStandardizeRequest") == expected_addr_req_fields
    assert _go_struct_fields("AddressCompareRequest") == expected_addr_cmp_req_fields
    assert _go_struct_fields("AddressDeduplicateRequest") == expected_addr_dedup_req_fields
    assert _go_struct_fields("AddressAutocompleteRequest") == expected_addr_auto_req_fields
    assert _go_struct_fields("CompanyStandardizeRequest") == expected_comp_req_fields
    assert _go_struct_fields("CompanyCompareRequest") == expected_comp_cmp_req_fields
    assert _go_struct_fields("CompanyDeduplicateRequest") == expected_comp_dedup_req_fields
    assert _go_struct_fields("PersonStandardizeRequest") == expected_per_req_fields
    assert _go_struct_fields("PersonCompareRequest") == expected_per_cmp_req_fields
    assert _go_struct_fields("PersonDeduplicateRequest") == expected_per_dedup_req_fields
    assert _go_struct_fields("JobTitleStandardizeRequest") == expected_title_req_fields
    assert _go_struct_fields("EmailStandardizeRequest") == expected_email_req_fields
    assert _go_struct_fields("EmailCompareRequest") == expected_email_cmp_req_fields
    assert _go_struct_fields("UrlStandardizeRequest") == expected_url_req_fields
    assert _go_struct_fields("UrlCompareRequest") == expected_url_cmp_req_fields
    assert _go_struct_fields("SocialStandardizeRequest") == expected_soc_req_fields
    assert _go_struct_fields("ContactStandardizeRequest") == expected_contact_req_fields
    assert _go_struct_fields("ContactCompareRequest") == expected_contact_cmp_req_fields
    assert _go_struct_fields("ContactClusterRequest") == expected_contact_cluster_req_fields
    assert _go_struct_fields("ContactBatchRequest") == expected_contact_batch_req_fields
    assert _go_struct_fields("PhoneExplainReport") == expected_explain_report_fields
    assert _go_struct_fields("PhoneIntelligence") == expected_intelligence_fields
    assert _go_struct_fields("PhoneExplanation") == expected_explanation_fields

    # .NET
    assert _dotnet_class_fields("ReadyResponse") == expected_ready_fields
    assert _dotnet_class_fields("StandardizedPhone") == expected_phone_fields
    assert _dotnet_class_fields("StandardizedAddress") == expected_address_fields
    assert _dotnet_class_fields("AddressComparisonResult") == expected_addr_cmp_fields
    assert _dotnet_class_fields("AddressCluster") == expected_addr_cluster_fields
    assert _dotnet_class_fields("AutocompleteSuggestion") == expected_auto_sug_fields
    assert _dotnet_class_fields("StandardizedCompany") == expected_company_fields
    assert _dotnet_class_fields("CompanyComparisonResult") == expected_company_cmp_fields
    assert _dotnet_class_fields("CompanyCluster") == expected_company_cluster_fields
    assert _dotnet_class_fields("StandardizedPerson") == expected_person_fields
    assert _dotnet_class_fields("PersonComparisonResult") == expected_person_cmp_fields
    assert _dotnet_class_fields("PersonCluster") == expected_person_cluster_fields
    assert _dotnet_class_fields("StandardizedJobTitle") == expected_title_fields
    assert _dotnet_class_fields("StandardizedEmail") == expected_email_fields
    assert _dotnet_class_fields("EmailComparisonResult") == expected_email_cmp_fields
    assert _dotnet_class_fields("StandardizedUrl") == expected_url_fields
    assert _dotnet_class_fields("UrlComparisonResult") == expected_url_cmp_fields
    assert _dotnet_class_fields("StandardizedSocial") == expected_social_fields
    assert _dotnet_class_fields("StandardizedContact") == expected_contact_fields
    assert _dotnet_class_fields("ContactComparisonResult") == expected_contact_cmp_fields
    assert _dotnet_class_fields("ContactCluster") == expected_contact_cluster_fields
    assert _dotnet_class_fields("CountryDialPlan") == expected_plan_fields
    assert _dotnet_class_fields("PhoneComparisonResult") == expected_cmp_fields
    assert _dotnet_class_fields("PhoneCluster") == expected_cluster_fields
    assert _dotnet_class_fields("PhoneStandardizeRequest") == expected_req_fields
    assert _dotnet_class_fields("PhoneBatchRequest") == expected_batch_fields
    assert _dotnet_class_fields("PhoneCompareRequest") == expected_cmp_req_fields
    assert _dotnet_class_fields("PhoneDeduplicateRequest") == expected_dedup_req_fields
    assert _dotnet_class_fields("AddressStandardizeRequest") == expected_addr_req_fields
    assert _dotnet_class_fields("AddressCompareRequest") == expected_addr_cmp_req_fields
    assert _dotnet_class_fields("AddressDeduplicateRequest") == expected_addr_dedup_req_fields
    assert _dotnet_class_fields("AddressAutocompleteRequest") == expected_addr_auto_req_fields
    assert _dotnet_class_fields("CompanyStandardizeRequest") == expected_comp_req_fields
    assert _dotnet_class_fields("CompanyCompareRequest") == expected_comp_cmp_req_fields
    assert _dotnet_class_fields("CompanyDeduplicateRequest") == expected_comp_dedup_req_fields
    assert _dotnet_class_fields("PersonStandardizeRequest") == expected_per_req_fields
    assert _dotnet_class_fields("PersonCompareRequest") == expected_per_cmp_req_fields
    assert _dotnet_class_fields("PersonDeduplicateRequest") == expected_per_dedup_req_fields
    assert _dotnet_class_fields("JobTitleStandardizeRequest") == expected_title_req_fields
    assert _dotnet_class_fields("EmailStandardizeRequest") == expected_email_req_fields
    assert _dotnet_class_fields("EmailCompareRequest") == expected_email_cmp_req_fields
    assert _dotnet_class_fields("UrlStandardizeRequest") == expected_url_req_fields
    assert _dotnet_class_fields("UrlCompareRequest") == expected_url_cmp_req_fields
    assert _dotnet_class_fields("SocialStandardizeRequest") == expected_soc_req_fields
    assert _dotnet_class_fields("ContactStandardizeRequest") == expected_contact_req_fields
    assert _dotnet_class_fields("ContactCompareRequest") == expected_contact_cmp_req_fields
    assert _dotnet_class_fields("ContactClusterRequest") == expected_contact_cluster_req_fields
    assert _dotnet_class_fields("ContactBatchRequest") == expected_contact_batch_req_fields
    assert _dotnet_class_fields("PhoneExplainReport") == expected_explain_report_fields
    assert _dotnet_class_fields("PhoneIntelligence") == expected_intelligence_fields
    assert _dotnet_class_fields("PhoneExplanation") == expected_explanation_fields

    assert _go_struct_fields("HealthResponse") == {"status", "version"}
    assert _dotnet_class_fields("HealthResponse") == {"status", "version"}

    # Client methods and signatures for all 29 HTTP endpoints across TypeScript, Go, and .NET
    ts_client = (SDKS_DIR / "typescript" / "src" / "client.ts").read_text(encoding="utf-8")
    for method, req_type, res_type, endpoint in (
        ("standardize", "PhoneStandardizeRequest", "StandardizedPhone", "/v1/standardize"),
        ("explain", "PhoneStandardizeRequest", "PhoneExplainReport", "/v1/explain"),
        ("compare", "PhoneCompareRequest", "PhoneComparisonResult", "/v1/compare"),
        ("standardizeAddress", "AddressStandardizeRequest", "StandardizedAddress", "/v1/address"),
        ("compareAddresses", "AddressCompareRequest", "AddressComparisonResult", "/v1/address/compare"),
        ("standardizeCompany", "CompanyStandardizeRequest", "StandardizedCompany", "/v1/company"),
        ("compareCompanies", "CompanyCompareRequest", "CompanyComparisonResult", "/v1/company/compare"),
        ("standardizePerson", "PersonStandardizeRequest", "StandardizedPerson", "/v1/person"),
        ("comparePersons", "PersonCompareRequest", "PersonComparisonResult", "/v1/person/compare"),
        ("standardizeJobTitle", "JobTitleStandardizeRequest", "StandardizedJobTitle", "/v1/job-title"),
        ("standardizeEmail", "EmailStandardizeRequest", "StandardizedEmail", "/v1/email"),
        ("compareEmails", "EmailCompareRequest", "EmailComparisonResult", "/v1/email/compare"),
        ("standardizeUrl", "UrlStandardizeRequest", "StandardizedUrl", "/v1/url"),
        ("compareUrls", "UrlCompareRequest", "UrlComparisonResult", "/v1/url/compare"),
        ("standardizeSocial", "SocialStandardizeRequest", "StandardizedSocial", "/v1/social"),
        ("standardizeContact", "ContactStandardizeRequest", "StandardizedContact", "/v1/contact"),
        ("compareContacts", "ContactCompareRequest", "ContactComparisonResult", "/v1/contact/compare"),
    ):
        assert re.search(
            rf"async\s+{method}\(\s*req:\s*{req_type}[\s\S]*?:\s*Promise<{res_type}>",
            ts_client,
        )
        assert endpoint in ts_client
    for extra_ts_method, extra_ts_endpoint in (
        ("health", "/health"),
        ("ready", "/ready"),
        ("deduplicate", "/v1/deduplicate"),
        ("batch", "/v1/batch"),
        ("getCountry", "/v1/countries/"),
        ("listCountries", "/v1/countries"),
        ("deduplicateAddresses", "/v1/address/deduplicate"),
        ("autocompleteAddress", "/v1/address/autocomplete"),
        ("deduplicateCompanies", "/v1/company/deduplicate"),
        ("deduplicatePersons", "/v1/person/deduplicate"),
        ("clusterContacts", "/v1/contact/cluster"),
        ("batchStandardizeContacts", "/v1/contact/batch"),
    ):
        assert f"async {extra_ts_method}(" in ts_client
        assert extra_ts_endpoint in ts_client

    ts_index = (SDKS_DIR / "typescript" / "src" / "index.ts").read_text(encoding="utf-8")
    assert "EntityStandardizerClient" in ts_index

    go_client = (SDKS_DIR / "go" / "client.go").read_text(encoding="utf-8")
    go_test = (SDKS_DIR / "go" / "client_test.go").read_text(encoding="utf-8")
    assert "func (c *Client) Health(ctx context.Context) (*HealthResponse, error)" in go_client
    assert "client.Health(" in go_test
    assert "func (c *Client) Ready(ctx context.Context) (*ReadyResponse, error)" in go_client
    assert "client.Ready(" in go_test
    for extra_go_method in ("GetCountry", "ListCountries"):
        assert f"func (c *Client) {extra_go_method}(" in go_client
        assert f"client.{extra_go_method}(" in go_test
    for method, req_type, res_type, endpoint in (
        ("Standardize", "PhoneStandardizeRequest", "StandardizedPhone", "/v1/standardize"),
        ("Explain", "PhoneStandardizeRequest", "PhoneExplainReport", "/v1/explain"),
        ("Compare", "PhoneCompareRequest", "PhoneComparisonResult", "/v1/compare"),
        ("Deduplicate", "PhoneDeduplicateRequest", "DeduplicateResponse", "/v1/deduplicate"),
        ("Batch", "PhoneBatchRequest", "BatchResponse", "/v1/batch"),
        ("StandardizeAddress", "AddressStandardizeRequest", "StandardizedAddress", "/v1/address"),
        ("CompareAddresses", "AddressCompareRequest", "AddressComparisonResult", "/v1/address/compare"),
        ("DeduplicateAddresses", "AddressDeduplicateRequest", "AddressDeduplicateResponse", "/v1/address/deduplicate"),
        ("AutocompleteAddress", "AddressAutocompleteRequest", "AddressAutocompleteResponse", "/v1/address/autocomplete"),
        ("StandardizeCompany", "CompanyStandardizeRequest", "StandardizedCompany", "/v1/company"),
        ("CompareCompanies", "CompanyCompareRequest", "CompanyComparisonResult", "/v1/company/compare"),
        ("DeduplicateCompanies", "CompanyDeduplicateRequest", "CompanyDeduplicateResponse", "/v1/company/deduplicate"),
        ("StandardizePerson", "PersonStandardizeRequest", "StandardizedPerson", "/v1/person"),
        ("ComparePersons", "PersonCompareRequest", "PersonComparisonResult", "/v1/person/compare"),
        ("DeduplicatePersons", "PersonDeduplicateRequest", "PersonDeduplicateResponse", "/v1/person/deduplicate"),
        ("StandardizeJobTitle", "JobTitleStandardizeRequest", "StandardizedJobTitle", "/v1/job-title"),
        ("StandardizeEmail", "EmailStandardizeRequest", "StandardizedEmail", "/v1/email"),
        ("CompareEmails", "EmailCompareRequest", "EmailComparisonResult", "/v1/email/compare"),
        ("StandardizeUrl", "UrlStandardizeRequest", "StandardizedUrl", "/v1/url"),
        ("CompareUrls", "UrlCompareRequest", "UrlComparisonResult", "/v1/url/compare"),
        ("StandardizeSocial", "SocialStandardizeRequest", "StandardizedSocial", "/v1/social"),
        ("StandardizeContact", "ContactStandardizeRequest", "StandardizedContact", "/v1/contact"),
        ("CompareContacts", "ContactCompareRequest", "ContactComparisonResult", "/v1/contact/compare"),
        ("ClusterContacts", "ContactClusterRequest", "ContactClusterResponse", "/v1/contact/cluster"),
        ("BatchStandardizeContacts", "ContactBatchRequest", "ContactBatchResponse", "/v1/contact/batch"),
    ):
        assert re.search(
            rf"func\s+\(c\s+\*Client\)\s+{method}\(ctx\s+context\.Context,\s*req\s+{req_type}\)\s*\(\*{res_type},\s*error\)",
            go_client,
        )
        assert f'"{endpoint}"' in go_client
        assert f'"{endpoint}"' in go_test and f"client.{method}(" in go_test

    dotnet_client = (SDKS_DIR / "dotnet" / "EntityStandardizerClient.cs").read_text(encoding="utf-8")
    assert "Task<HealthResponse?> HealthAsync(" in dotnet_client
    assert "Task<ReadyResponse?> ReadyAsync(" in dotnet_client
    for extra_cs_method in ("GetCountryAsync", "ListCountriesAsync"):
        assert f" {extra_cs_method}(" in dotnet_client
    for method, req_type, res_type, endpoint in (
        ("StandardizeAsync", "PhoneStandardizeRequest", "StandardizedPhone", "/v1/standardize"),
        ("BatchAsync", "PhoneBatchRequest", "PhoneBatchResponse", "/v1/batch"),
        ("ExplainAsync", "PhoneStandardizeRequest", "PhoneExplainReport", "/v1/explain"),
        ("CompareAsync", "PhoneCompareRequest", "PhoneComparisonResult", "/v1/compare"),
        ("DeduplicateAsync", "PhoneDeduplicateRequest", "PhoneDeduplicateResponse", "/v1/deduplicate"),
        ("StandardizeAddressAsync", "AddressStandardizeRequest", "StandardizedAddress", "/v1/address"),
        ("CompareAddressesAsync", "AddressCompareRequest", "AddressComparisonResult", "/v1/address/compare"),
        ("DeduplicateAddressesAsync", "AddressDeduplicateRequest", "AddressDeduplicateResponse", "/v1/address/deduplicate"),
        ("AutocompleteAddressAsync", "AddressAutocompleteRequest", "AddressAutocompleteResponse", "/v1/address/autocomplete"),
        ("StandardizeCompanyAsync", "CompanyStandardizeRequest", "StandardizedCompany", "/v1/company"),
        ("CompareCompaniesAsync", "CompanyCompareRequest", "CompanyComparisonResult", "/v1/company/compare"),
        ("DeduplicateCompaniesAsync", "CompanyDeduplicateRequest", "CompanyDeduplicateResponse", "/v1/company/deduplicate"),
        ("StandardizePersonAsync", "PersonStandardizeRequest", "StandardizedPerson", "/v1/person"),
        ("ComparePersonsAsync", "PersonCompareRequest", "PersonComparisonResult", "/v1/person/compare"),
        ("DeduplicatePersonsAsync", "PersonDeduplicateRequest", "PersonDeduplicateResponse", "/v1/person/deduplicate"),
        ("StandardizeJobTitleAsync", "JobTitleStandardizeRequest", "StandardizedJobTitle", "/v1/job-title"),
        ("StandardizeEmailAsync", "EmailStandardizeRequest", "StandardizedEmail", "/v1/email"),
        ("CompareEmailsAsync", "EmailCompareRequest", "EmailComparisonResult", "/v1/email/compare"),
        ("StandardizeUrlAsync", "UrlStandardizeRequest", "StandardizedUrl", "/v1/url"),
        ("CompareUrlsAsync", "UrlCompareRequest", "UrlComparisonResult", "/v1/url/compare"),
        ("StandardizeSocialAsync", "SocialStandardizeRequest", "StandardizedSocial", "/v1/social"),
        ("StandardizeContactAsync", "ContactStandardizeRequest", "StandardizedContact", "/v1/contact"),
        ("CompareContactsAsync", "ContactCompareRequest", "ContactComparisonResult", "/v1/contact/compare"),
        ("ClusterContactsAsync", "ContactClusterRequest", "ContactClusterResponse", "/v1/contact/cluster"),
        ("BatchStandardizeContactsAsync", "ContactBatchRequest", "ContactBatchResponse", "/v1/contact/batch"),
    ):
        assert re.search(
            rf"public\s+async\s+Task<{res_type}\?>\s+{method}\(\s*{req_type}\s+request",
            dotnet_client,
        )
        assert f'"{endpoint}"' in dotnet_client


def test_version_and_openapi_docs_sync() -> None:
    import json

    import entity_standardizer
    import entity_standardizer.address as address_standardizer
    from entity_standardizer.mcp.server import handle_mcp_request
    from entity_standardizer.server import app

    repo_root = Path(__file__).resolve().parent.parent
    version = entity_standardizer.__version__
    assert version == "2.1.0"
    assert address_standardizer.__version__ == version
    assert app.version == version

    mcp_init = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert mcp_init is not None
    assert mcp_init["result"]["serverInfo"]["name"] == "entity-standardizer-mcp"
    assert mcp_init["result"]["serverInfo"]["version"] == version

    pyproject = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{version}"' in pyproject

    cargo_toml = (repo_root / "Cargo.toml").read_text(encoding="utf-8")
    assert f'version = "{version}"' in cargo_toml

    ts_pkg = json.loads((SDKS_DIR / "typescript" / "package.json").read_text(encoding="utf-8"))
    assert ts_pkg["version"] == version

    csproj = (SDKS_DIR / "dotnet" / "EntityStandardizer.Client.csproj").read_text(encoding="utf-8")
    assert f"<Version>{version}</Version>" in csproj

    openapi_path = repo_root / "docs" / "openapi.json"
    saved_openapi = json.loads(openapi_path.read_text(encoding="utf-8"))
    live_openapi = app.openapi()
    assert saved_openapi == live_openapi

    mkdocs_text = (repo_root / "mkdocs.yml").read_text(encoding="utf-8")
    nav_md_files = re.findall(r":\s*([A-Za-z0-9_/-]+\.md)\b", mkdocs_text)
    assert len(nav_md_files) >= 12
    for rel_md in nav_md_files:
        assert (repo_root / "docs" / rel_md).is_file(), f"Missing docs/{rel_md} referenced in mkdocs.yml"

    import inspect
    import entity_standardizer.arrow as arrow_mod
    from entity_standardizer.cli import build_parser

    live_paths = [
        r.path
        for r in app.routes
        if hasattr(r, "methods") and (r.path.startswith("/v1/") or r.path in ("/health", "/ready"))
    ]
    assert len(live_paths) == 29
    live_v1_paths = [p for p in live_paths if p.startswith("/v1/")]
    assert len(live_v1_paths) == 27

    mcp_tools_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert mcp_tools_resp is not None
    live_mcp_tools = [t["name"] for t in mcp_tools_resp["result"]["tools"]]
    assert len(live_mcp_tools) == 25

    parser = build_parser()
    subparsers = [a for a in parser._actions if hasattr(a, "choices") and isinstance(a.choices, dict)][0]
    live_cli_cmds = list(subparsers.choices.keys())
    assert len(live_cli_cmds) == 24

    arrow_funcs = [
        name
        for name in dir(arrow_mod)
        if name.startswith("standardize_") and (name.endswith("_arrow") or name.endswith("_polars"))
    ]
    assert len(arrow_funcs) == 16

    udf_names = re.findall(r'create_function\(\s*"([^"]+)"', inspect.getsource(arrow_mod.register_duckdb_udfs))
    assert len(udf_names) == 15

    readme_text = (repo_root / "README.md").read_text(encoding="utf-8")
    agents_text = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
    llms_text = (repo_root / "llms.txt").read_text(encoding="utf-8")
    llms_full_text = (repo_root / "llms-full.txt").read_text(encoding="utf-8")
    sdks_readme_text = (SDKS_DIR / "README.md").read_text(encoding="utf-8")
    ts_readme_text = (SDKS_DIR / "typescript" / "README.md").read_text(encoding="utf-8")
    dotnet_readme_text = (SDKS_DIR / "dotnet" / "README.md").read_text(encoding="utf-8")
    go_readme_text = (SDKS_DIR / "go" / "README.md").read_text(encoding="utf-8")
    api_ref_text = (repo_root / "docs" / "api_reference.md").read_text(encoding="utf-8")
    api_endpoints_text = (repo_root / "docs" / "api_endpoints.md").read_text(encoding="utf-8")
    operations_text = (repo_root / "docs" / "operations.md").read_text(encoding="utf-8")
    python_api_text = (repo_root / "docs" / "python_api.md").read_text(encoding="utf-8")
    agent_guide_text = (repo_root / "docs" / "ai_agent_guide.md").read_text(encoding="utf-8")

    for doc_text in (readme_text, agents_text, llms_text, llms_full_text, api_ref_text):
        assert "compare_addresses" in doc_text
        assert "deduplicate_addresses" in doc_text
        assert "standardize_socials_arrow" in doc_text

    assert "additional_persons" in api_ref_text
    assert "COMPOUND_PERSON_SPLIT" in api_ref_text

    for path in live_paths:
        assert path in llms_full_text
        assert path in sdks_readme_text
        assert path in ts_readme_text
        assert path in dotnet_readme_text
        assert path in go_readme_text
        assert path in api_ref_text
        assert path in api_endpoints_text
        assert path in operations_text

    for tool_name in live_mcp_tools:
        assert tool_name in llms_full_text
        assert tool_name in api_ref_text
        assert tool_name in agent_guide_text

    for cli_cmd in live_cli_cmds:
        assert f"`{cli_cmd}`" in llms_full_text
        assert f"`{cli_cmd}`" in api_ref_text

    for fn_name in arrow_funcs:
        assert fn_name in llms_text
        assert fn_name in llms_full_text
        assert fn_name in api_ref_text
        assert fn_name in python_api_text

    for udf_name in udf_names:
        assert udf_name in llms_full_text
        assert udf_name in api_ref_text

    assert (SDKS_DIR / "dotnet" / "tests" / "EntityStandardizer.Client.Tests.csproj").is_file()
    assert (SDKS_DIR / "dotnet" / "tests" / "Program.cs").is_file()
    assert "mkdocstrings:" in mkdocs_text

    def _heading_slug(heading: str) -> str:
        clean = re.sub(r"`", "", heading).strip().lower()
        clean = re.sub(r"[^a-z0-9\s-]", "", clean).strip()
        return re.sub(r"\s+", "-", clean)

    # Verify all relative markdown links and #anchors in root and docs resolve cleanly
    for md_file in [
        repo_root / "README.md",
        repo_root / "AGENTS.md",
        repo_root / "llms.txt",
        SDKS_DIR / "README.md",
        *(repo_root / "docs").glob("*.md"),
    ]:
        content = md_file.read_text(encoding="utf-8")
        if md_file.parent == repo_root / "docs":
            assert "](../" not in content, f"MkDocs strict mode disallows parent-relative link in {md_file}"
        for target in re.findall(r"\]\(([^)\s]+)\)", content):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            path_part, _, anchor = target.partition("#")
            resolved = (md_file.parent / path_part).resolve() if path_part else md_file.resolve()
            assert resolved.exists(), f"Broken relative link {target!r} in {md_file}"
            if anchor:
                headings = {
                    _heading_slug(m)
                    for m in re.findall(r"^#{1,6}\s+(.+)$", resolved.read_text(encoding="utf-8"), flags=re.M)
                }
                assert anchor in headings, f"Broken heading anchor #{anchor} in {target!r} from {md_file}"



