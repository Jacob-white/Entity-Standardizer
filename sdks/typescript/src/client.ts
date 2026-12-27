/**
 * Typed HTTP Client & Offline As-You-Type Formatter for Entity & Phone Standardizer.
 */

import {
  AddressAutocompleteRequest,
  AddressCluster,
  AddressCompareRequest,
  AddressComparisonResult,
  AddressDeduplicateRequest,
  AddressStandardizeRequest,
  AutocompleteSuggestion,
  CompanyCluster,
  CompanyCompareRequest,
  CompanyComparisonResult,
  CompanyDeduplicateRequest,
  CompanyStandardizeRequest,
  ContactBatchRequest,
  ContactCluster,
  ContactClusterRequest,
  ContactCompareRequest,
  ContactComparisonResult,
  ContactStandardizeRequest,
  CountryDialPlan,
  EmailCompareRequest,
  EmailComparisonResult,
  EmailStandardizeRequest,
  JobTitleStandardizeRequest,
  PersonCluster,
  PersonCompareRequest,
  PersonComparisonResult,
  PersonDeduplicateRequest,
  PersonStandardizeRequest,
  PhoneBatchRequest,
  PhoneCluster,
  PhoneCompareRequest,
  PhoneComparisonResult,
  PhoneDeduplicateRequest,
  PhoneExplainReport,
  PhoneStandardizeRequest,
  ReadyResponse,
  SocialStandardizeRequest,
  StandardizedAddress,
  StandardizedCompany,
  StandardizedContact,
  StandardizedEmail,
  StandardizedJobTitle,
  StandardizedPerson,
  StandardizedPhone,
  StandardizedSocial,
  StandardizedUrl,
  UrlCompareRequest,
  UrlComparisonResult,
  UrlStandardizeRequest,
} from "./types.js";

export interface ClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  headers?: Record<string, string>;
  apiKey?: string;
}

export interface RequestOptions {
  signal?: AbortSignal;
}

export class EntityStandardizerError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly path: string;

  constructor(message: string, status: number, path: string, detail: unknown = undefined) {
    super(message);
    this.name = "EntityStandardizerError";
    this.status = status;
    this.path = path;
    this.detail = detail;
  }
}

/**
 * Instant client-side as-you-type national/international formatter for responsive UI inputs.
 */
export function formatAsYouType(raw: string, countryIso2: string = "US"): string {
  const trimmed = raw.trim();
  const hasPlus = trimmed.startsWith("+");
  const digits = trimmed.replace(/\D+/g, "");
  if (!digits) return hasPlus ? "+" : "";

  if (!hasPlus && (countryIso2 === "US" || countryIso2 === "CA" || countryIso2 === "PR")) {
    const clean = digits.length >= 11 && digits.startsWith("1") ? digits.slice(1) : digits;
    if (clean.length <= 3) return `(${clean}`;
    if (clean.length <= 6) return `(${clean.slice(0, 3)}) ${clean.slice(3)}`;
    const base = `(${clean.slice(0, 3)}) ${clean.slice(3, 6)}-${clean.slice(6, 10)}`;
    return clean.length > 10 ? `${base} x${clean.slice(10)}` : base;
  }

  if (hasPlus && digits.startsWith("1")) {
    const nsn = digits.slice(1);
    if (!nsn) return "+1";
    if (nsn.length <= 3) return `+1 (${nsn}`;
    if (nsn.length <= 6) return `+1 (${nsn.slice(0, 3)}) ${nsn.slice(3)}`;
    const base = `+1 (${nsn.slice(0, 3)}) ${nsn.slice(3, 6)}-${nsn.slice(6, 10)}`;
    return nsn.length > 10 ? `${base} x${nsn.slice(10)}` : base;
  }

  return hasPlus ? `+${digits}` : digits;
}

export class EntityStandardizerClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly headers: Record<string, string>;

  constructor(options: ClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch;
    const baseHeaders: Record<string, string> = { ...(options.headers ?? {}) };
    if (options.apiKey !== undefined && options.apiKey !== "") {
      const hasApiKey = Object.keys(baseHeaders).some((k) => k.toLowerCase() === "x-api-key");
      if (!hasApiKey) {
        baseHeaders["X-API-Key"] = options.apiKey;
      }
    }
    this.headers = baseHeaders;
  }

  private async requestJson<T>(
    method: "GET" | "POST",
    path: string,
    body?: unknown,
    options?: RequestOptions,
    actionLabel?: string
  ): Promise<T> {
    const headers: Record<string, string> = { ...this.headers };
    if (method === "POST") {
      const hasContentType = Object.keys(headers).some((k) => k.toLowerCase() === "content-type");
      if (!hasContentType) {
        headers["Content-Type"] = "application/json";
      }
    }
    const fetchFn = this.fetchImpl;
    const res = await fetchFn(`${this.baseUrl}${path}`, {
      method,
      headers,
      body: method === "POST" ? JSON.stringify(body) : undefined,
      signal: options?.signal,
    });
    if (!res.ok) {
      let detail: unknown;
      try {
        const errPayload = (await res.json()) as Record<string, unknown> | null;
        if (errPayload && typeof errPayload === "object" && "detail" in errPayload) {
          detail = errPayload.detail;
        } else {
          detail = errPayload;
        }
      } catch {
        detail = undefined;
      }
      const detailText =
        typeof detail === "string"
          ? `: ${detail}`
          : detail !== undefined
            ? `: ${JSON.stringify(detail)}`
            : "";
      const prefix = actionLabel ?? `Request ${method} ${path}`;
      throw new EntityStandardizerError(
        `${prefix} failed with status ${res.status}${detailText}`,
        res.status,
        path,
        detail
      );
    }
    return (await res.json()) as T;
  }

  async health(options?: RequestOptions): Promise<{ status: string; version: string }> {
    return this.requestJson<{ status: string; version: string }>(
      "GET",
      "/health",
      undefined,
      options,
      "Health check"
    );
  }

  async ready(options?: RequestOptions): Promise<ReadyResponse> {
    return this.requestJson<ReadyResponse>("GET", "/ready", undefined, options, "Ready check");
  }

  async standardize(
    req: PhoneStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedPhone> {
    return this.requestJson<StandardizedPhone>("POST", "/v1/standardize", req, options, "Standardize");
  }

  async explain(
    req: PhoneStandardizeRequest,
    options?: RequestOptions
  ): Promise<PhoneExplainReport> {
    return this.requestJson<PhoneExplainReport>("POST", "/v1/explain", req, options, "Explain");
  }

  async compare(
    req: PhoneCompareRequest,
    options?: RequestOptions
  ): Promise<PhoneComparisonResult> {
    return this.requestJson<PhoneComparisonResult>("POST", "/v1/compare", req, options, "Compare");
  }

  async deduplicate(
    req: PhoneDeduplicateRequest,
    options?: RequestOptions
  ): Promise<{ cluster_count: number; clusters: PhoneCluster[] }> {
    return this.requestJson<{ cluster_count: number; clusters: PhoneCluster[] }>(
      "POST",
      "/v1/deduplicate",
      req,
      options,
      "Deduplicate"
    );
  }

  async batch(
    req: PhoneBatchRequest,
    options?: RequestOptions
  ): Promise<{ count: number; results: StandardizedPhone[] }> {
    return this.requestJson<{ count: number; results: StandardizedPhone[] }>(
      "POST",
      "/v1/batch",
      req,
      options,
      "Batch"
    );
  }

  async getCountry(identifier: string, options?: RequestOptions): Promise<CountryDialPlan> {
    const trimmed = identifier.trim();
    if (
      !trimmed ||
      trimmed === "." ||
      trimmed === ".." ||
      trimmed.includes("/") ||
      trimmed.includes("\\")
    ) {
      throw new Error("Country identifier must be a non-empty code or name.");
    }
    return this.requestJson<CountryDialPlan>(
      "GET",
      `/v1/countries/${encodeURIComponent(trimmed)}`,
      undefined,
      options,
      "Country lookup"
    );
  }

  async listCountries(
    options?: RequestOptions
  ): Promise<{ count: number; countries: CountryDialPlan[] }> {
    return this.requestJson<{ count: number; countries: CountryDialPlan[] }>(
      "GET",
      "/v1/countries",
      undefined,
      options,
      "List countries"
    );
  }

  async standardizeAddress(
    req: AddressStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedAddress> {
    return this.requestJson<StandardizedAddress>(
      "POST",
      "/v1/address",
      req,
      options,
      "Standardize address"
    );
  }

  async compareAddresses(
    req: AddressCompareRequest,
    options?: RequestOptions
  ): Promise<AddressComparisonResult> {
    return this.requestJson<AddressComparisonResult>(
      "POST",
      "/v1/address/compare",
      req,
      options,
      "Compare addresses"
    );
  }

  async deduplicateAddresses(
    req: AddressDeduplicateRequest,
    options?: RequestOptions
  ): Promise<{ cluster_count: number; clusters: AddressCluster[] }> {
    return this.requestJson<{ cluster_count: number; clusters: AddressCluster[] }>(
      "POST",
      "/v1/address/deduplicate",
      req,
      options,
      "Deduplicate addresses"
    );
  }

  async autocompleteAddress(
    req: AddressAutocompleteRequest,
    options?: RequestOptions
  ): Promise<{ count: number; suggestions: AutocompleteSuggestion[] }> {
    return this.requestJson<{ count: number; suggestions: AutocompleteSuggestion[] }>(
      "POST",
      "/v1/address/autocomplete",
      req,
      options,
      "Autocomplete address"
    );
  }

  async standardizeCompany(
    req: CompanyStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedCompany> {
    return this.requestJson<StandardizedCompany>(
      "POST",
      "/v1/company",
      req,
      options,
      "Standardize company"
    );
  }

  async compareCompanies(
    req: CompanyCompareRequest,
    options?: RequestOptions
  ): Promise<CompanyComparisonResult> {
    return this.requestJson<CompanyComparisonResult>(
      "POST",
      "/v1/company/compare",
      req,
      options,
      "Compare companies"
    );
  }

  async deduplicateCompanies(
    req: CompanyDeduplicateRequest,
    options?: RequestOptions
  ): Promise<{ cluster_count: number; clusters: CompanyCluster[] }> {
    return this.requestJson<{ cluster_count: number; clusters: CompanyCluster[] }>(
      "POST",
      "/v1/company/deduplicate",
      req,
      options,
      "Deduplicate companies"
    );
  }

  async standardizePerson(
    req: PersonStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedPerson> {
    return this.requestJson<StandardizedPerson>(
      "POST",
      "/v1/person",
      req,
      options,
      "Standardize person"
    );
  }

  async comparePersons(
    req: PersonCompareRequest,
    options?: RequestOptions
  ): Promise<PersonComparisonResult> {
    return this.requestJson<PersonComparisonResult>(
      "POST",
      "/v1/person/compare",
      req,
      options,
      "Compare persons"
    );
  }

  async deduplicatePersons(
    req: PersonDeduplicateRequest,
    options?: RequestOptions
  ): Promise<{ cluster_count: number; clusters: PersonCluster[] }> {
    return this.requestJson<{ cluster_count: number; clusters: PersonCluster[] }>(
      "POST",
      "/v1/person/deduplicate",
      req,
      options,
      "Deduplicate persons"
    );
  }

  async standardizeJobTitle(
    req: JobTitleStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedJobTitle> {
    return this.requestJson<StandardizedJobTitle>(
      "POST",
      "/v1/job-title",
      req,
      options,
      "Standardize job title"
    );
  }

  async standardizeEmail(
    req: EmailStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedEmail> {
    return this.requestJson<StandardizedEmail>(
      "POST",
      "/v1/email",
      req,
      options,
      "Standardize email"
    );
  }

  async compareEmails(
    req: EmailCompareRequest,
    options?: RequestOptions
  ): Promise<EmailComparisonResult> {
    return this.requestJson<EmailComparisonResult>(
      "POST",
      "/v1/email/compare",
      req,
      options,
      "Compare emails"
    );
  }

  async standardizeUrl(
    req: UrlStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedUrl> {
    return this.requestJson<StandardizedUrl>("POST", "/v1/url", req, options, "Standardize url");
  }

  async compareUrls(
    req: UrlCompareRequest,
    options?: RequestOptions
  ): Promise<UrlComparisonResult> {
    return this.requestJson<UrlComparisonResult>(
      "POST",
      "/v1/url/compare",
      req,
      options,
      "Compare urls"
    );
  }

  async standardizeSocial(
    req: SocialStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedSocial> {
    return this.requestJson<StandardizedSocial>(
      "POST",
      "/v1/social",
      req,
      options,
      "Standardize social"
    );
  }

  async standardizeContact(
    req: ContactStandardizeRequest,
    options?: RequestOptions
  ): Promise<StandardizedContact> {
    return this.requestJson<StandardizedContact>(
      "POST",
      "/v1/contact",
      req,
      options,
      "Standardize contact"
    );
  }

  async compareContacts(
    req: ContactCompareRequest,
    options?: RequestOptions
  ): Promise<ContactComparisonResult> {
    return this.requestJson<ContactComparisonResult>(
      "POST",
      "/v1/contact/compare",
      req,
      options,
      "Compare contacts"
    );
  }

  async clusterContacts(
    req: ContactClusterRequest,
    options?: RequestOptions
  ): Promise<{ cluster_count: number; clusters: ContactCluster[] }> {
    return this.requestJson<{ cluster_count: number; clusters: ContactCluster[] }>(
      "POST",
      "/v1/contact/cluster",
      req,
      options,
      "Cluster contacts"
    );
  }

  async batchStandardizeContacts(
    req: ContactBatchRequest,
    options?: RequestOptions
  ): Promise<{ count: number; results: StandardizedContact[] }> {
    return this.requestJson<{ count: number; results: StandardizedContact[] }>(
      "POST",
      "/v1/contact/batch",
      req,
      options,
      "Batch standardize contacts"
    );
  }
}

export { EntityStandardizerClient as PhoneStandardizerClient };

