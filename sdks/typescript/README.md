# `@entity-standardizer/client` — TypeScript & React SDK (`v2.1.0`)

Typed client library, offline `formatAsYouType` formatter, and headless `PhoneInputController` / `usePhoneInput()` React hook for the **Entity Standardizer** microservice (`entity_standardizer.server:app`).

## Quickstart

```ts
import {
  EntityStandardizerClient,
  formatAsYouType,
  PhoneInputController,
} from "@entity-standardizer/client";

const client = new EntityStandardizerClient({ baseUrl: "http://127.0.0.1:8000" });

// 1. Joint Multi-Pillar Contact Standardization & Comparison
const contact = await client.standardizeContact({
  street1: "350 Fifth Ave Tel: 555-2368",
  city: "New York",
  postal_code: "10118",
  organization: "The Acme Holdings, Inc. /DE/",
  person_name: "Smith, Dr. Bob J.",
  job_title: "SVP & CCO",
  email: "Bob.Smith+crm@gmial.com",
});
console.log(contact.phone.e164);                 // "+12125552368"
console.log(contact.organization?.company_key);  // "ACME HOLDINGS|INC"
console.log(contact.person?.person_root_key);    // "SMITH|ROBERT"
console.log(contact.job_title?.normalized_title); // "SENIOR VICE PRESIDENT AND CHIEF COMPLIANCE OFFICER"

const contactMatch = await client.compareContacts({
  contact_a: { organization: "Acme Holdings Inc", person_name: "Bob Smith", email: "bsmith@acme.com" },
  contact_b: { organization: "The Acme Holdings, Inc. /DE/", person_name: "Robert Smith", email: "bsmith+vip@acme.com" },
});
console.log(contactMatch.is_match, contactMatch.matched_pillars);

// 2. Standalone Organization, Person, Job Title, Email, URL, Social, Address & Phone
const company = await client.standardizeCompany({ name: "KKR Opportunities III S.à r.l." });
console.log(company.legal_name); // "KKR OPPORTUNITIES III SARL"

const companyCmp = await client.compareCompanies({
  company_a: "Pacific Investment Management Company LLC (PIMCO)",
  company_b: "PIMCO LLC",
});
console.log(companyCmp.is_match, companyCmp.match_type); // true, "ALIAS_MATCH"

const personCmp = await client.comparePersons({
  person_a: "Dr. Bob J. Smith, CFA",
  person_b: "Robert Smith",
});
console.log(personCmp.is_match, personCmp.match_type); // true, "ROOT_NAME_MATCH"

const title = await client.standardizeJobTitle({ title: "EVP & GC" });
console.log(title.normalized_title, title.is_executive); // "EXECUTIVE VICE PRESIDENT AND GENERAL COUNSEL", true

const phone = await client.standardize({ phone: "1-800-FLOWERS ext 104" });
console.log(phone.e164); // "+18003569377"
```

## Available Client Methods (29 Operations)

- `health()` — `GET /health`
- `ready()` — `GET /ready`
- `standardizeContact(req)` — `POST /v1/contact`
- `compareContacts(req)` — `POST /v1/contact/compare`
- `clusterContacts(req)` — `POST /v1/contact/cluster`
- `batchStandardizeContacts(req)` — `POST /v1/contact/batch`
- `standardizeCompany(req)` — `POST /v1/company`
- `compareCompanies(req)` — `POST /v1/company/compare`
- `deduplicateCompanies(req)` — `POST /v1/company/deduplicate`
- `standardizePerson(req)` — `POST /v1/person`
- `comparePersons(req)` — `POST /v1/person/compare`
- `deduplicatePersons(req)` — `POST /v1/person/deduplicate`
- `standardizeJobTitle(req)` — `POST /v1/job-title`
- `standardizeEmail(req)` — `POST /v1/email`
- `compareEmails(req)` — `POST /v1/email/compare`
- `standardizeUrl(req)` — `POST /v1/url`
- `compareUrls(req)` — `POST /v1/url/compare`
- `standardizeSocial(req)` — `POST /v1/social`
- `standardizeAddress(req)` — `POST /v1/address`
- `compareAddresses(req)` — `POST /v1/address/compare`
- `deduplicateAddresses(req)` — `POST /v1/address/deduplicate`
- `autocompleteAddress(req)` — `POST /v1/address/autocomplete`
- `standardize(req)` — `POST /v1/standardize`
- `explain(req)` — `POST /v1/explain`
- `compare(req)` — `POST /v1/compare`
- `deduplicate(req)` — `POST /v1/deduplicate`
- `batch(req)` — `POST /v1/batch`
- `listCountries()` — `GET /v1/countries`
- `getCountry(identifier)` — `GET /v1/countries/{identifier}`

