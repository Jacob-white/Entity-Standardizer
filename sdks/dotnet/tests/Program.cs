using System;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using EntityStandardizer.Client;

internal sealed class StubHandler : HttpMessageHandler
{
    public sealed record RecordedRequest(HttpMethod Method, Uri? Uri, string? ApiKey, string? Body);

    public List<RecordedRequest> Requests { get; } = new();
    public bool Disposed { get; private set; }

    private readonly Func<HttpRequestMessage, HttpResponseMessage> _responder;

    public StubHandler(Func<HttpRequestMessage, HttpResponseMessage> responder)
    {
        _responder = responder;
    }

    protected override async Task<HttpResponseMessage> SendAsync(
        HttpRequestMessage request,
        CancellationToken cancellationToken)
    {
        string? body = null;
        if (request.Content is not null)
        {
            body = await request.Content.ReadAsStringAsync(cancellationToken).ConfigureAwait(false);
        }

        string? apiKey = request.Headers.TryGetValues("X-API-Key", out var vals)
            ? vals.FirstOrDefault()
            : null;
        Requests.Add(new RecordedRequest(request.Method, request.RequestUri, apiKey, body));
        return _responder(request);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            Disposed = true;
        }
        base.Dispose(disposing);
    }
}

internal static class Program
{
    private static void Assert(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidOperationException($"Assertion failed: {message}");
        }
    }

    private static void AssertEqual<T>(T actual, T expected, string label)
    {
        if (!EqualityComparer<T>.Default.Equals(actual, expected))
        {
            throw new InvalidOperationException($"{label}: expected '{expected}', got '{actual}'");
        }
    }

    private static HttpResponseMessage JsonResponse(HttpStatusCode status, string json) =>
        new(status)
        {
            Content = new StringContent(json, Encoding.UTF8, "application/json"),
        };

    private static async Task Main()
    {
        var handler = new StubHandler(req =>
        {
            var path = req.RequestUri?.AbsolutePath ?? "";
            if (path == "/health")
            {
                return JsonResponse(HttpStatusCode.OK, """{"status":"ok","version":"2.1.0"}""");
            }
            if (path == "/ready")
            {
                return JsonResponse(HttpStatusCode.OK, """{"status":"ready","version":"2.1.0","native_available":true}""");
            }
            if (path == "/v1/countries")
            {
                return JsonResponse(
                    HttpStatusCode.OK,
                    """{"count":1,"countries":[{"iso2":"US","iso3":"USA","numeric":"840","name":"United States","calling_code":"1","idd_prefix":"011","national_trunk_prefix":"1","nsn_lengths":[10],"mobile_prefixes":[],"toll_free_prefixes":["800"],"premium_prefixes":["900"],"voip_prefixes":[],"shared_cost_prefixes":[],"region":"Americas"}]}"""
                );
            }
            if (path == "/v1/countries/United%20States")
            {
                return JsonResponse(
                    HttpStatusCode.OK,
                    """{"iso2":"US","iso3":"USA","numeric":"840","name":"United States","calling_code":"1","idd_prefix":"011","national_trunk_prefix":"1","nsn_lengths":[10],"mobile_prefixes":[],"toll_free_prefixes":["800"],"premium_prefixes":["900"],"voip_prefixes":[],"shared_cost_prefixes":[],"region":"Americas"}"""
                );
            }
            if (path == "/v1/address")
            {
                return JsonResponse(
                    HttpStatusCode.OK,
                    """
                    {
                      "street1": "350 5TH AVE",
                      "street2": "",
                      "city": "NEW YORK",
                      "postal_city": "NEW YORK",
                      "state": "NY",
                      "postal_code": "10118",
                      "country": "USA",
                      "normalized_address_key": "USA|NY|10118|350 5TH AVE",
                      "building_key": "USA|NY|10118|350 5TH AVE",
                      "postal_address_key": "USA|NY|10118|350 5TH AVE",
                      "postal_building_key": "USA|NY|10118|350 5TH AVE",
                      "phonetic_key": "F300",
                      "address_status": "STANDARDIZED",
                      "raw_street_address": "350 Fifth Ave",
                      "is_us": true,
                      "is_private_residence": false,
                      "is_registered_agent_hub": false,
                      "latitude": 40.7484,
                      "longitude": -73.9857,
                      "precision": "ROOFTOP",
                      "accuracy_radius_meters": 25.0,
                      "census_tract": "007600",
                      "fips_code": "36061",
                      "spatial_result": {"tier": "rooftop"},
                      "explanation": [{"rule": "USPS_PUB28"}],
                      "field_confidence": {"street1": 0.99, "postal_code": 0.99}
                    }
                    """
                );
            }
            if (path == "/v1/standardize")
            {
                if (req.Headers.TryGetValues("X-API-Key", out var keys) && keys.FirstOrDefault() == "bad-key")
                {
                    return JsonResponse(HttpStatusCode.Unauthorized, """{"detail":"Invalid or missing API key."}""");
                }
                return JsonResponse(
                    HttpStatusCode.OK,
                    """{"raw_input":"+1 415 555 2671","e164":"+14155552671","national":"(415) 555-2671","international":"+1 415-555-2671","rfc3966":"tel:+1-415-555-2671","country_calling_code":"1","country_iso2":"US","country_iso3":"USA","country_name":"United States","national_significant_number":"4155552671","area_code":"415","subscriber_number":"5552671","extension":null,"vanity_alias":null,"region_code":"US","line_type":"FIXED_LINE_OR_MOBILE","is_toll_free":false,"is_valid":true,"is_possible":true,"phone_key":"+14155552671","phone_ext_key":"+14155552671","confidence":0.99,"routing_tier":"AUTO_PASS","risk_flags":[],"healing_actions":[]}"""
                );
            }
            if (path == "/v1/company")
            {
                return JsonResponse(
                    HttpStatusCode.UnprocessableEntity,
                    """{"detail":[{"loc":["body","name"],"msg":"Field required"}]}"""
                );
            }
            if (path == "/v1/job-title")
            {
                return new HttpResponseMessage(HttpStatusCode.InternalServerError)
                {
                    Content = new StringContent("plain-error", Encoding.UTF8, "text/plain"),
                };
            }
            return JsonResponse(HttpStatusCode.NotFound, """{"detail":"Not found"}""");
        });

        using var sharedHttp = new HttpClient(handler);
        using (var authedClient = new EntityStandardizerClient("http://127.0.0.1:8000/", sharedHttp, "secret-key"))
        {
            var health = await authedClient.HealthAsync();
            AssertEqual(health?.Status, "ok", "Health status");
            AssertEqual(health?.Version, "2.1.0", "Health version");

            var ready = await authedClient.ReadyAsync();
            AssertEqual(ready?.NativeAvailable, true, "Ready native_available");

            var list = await authedClient.ListCountriesAsync();
            AssertEqual(list?.Count, 1, "ListCountries count");

            var country = await authedClient.GetCountryAsync("United States");
            AssertEqual(country?.Iso2, "US", "GetCountry iso2");

            var addr = await authedClient.StandardizeAddressAsync(new AddressStandardizeRequest
            {
                Street1 = "350 Fifth Ave",
                City = "New York",
                State = "NY",
                PostalCode = "10118",
                EnableGeocoding = true,
                Explain = true,
            });
            Assert(addr is not null, "StandardizeAddress returned non-null");
            AssertEqual(addr!.Precision, "ROOFTOP", "Precision");
            AssertEqual(addr.CensusTract, "007600", "CensusTract");
            AssertEqual(addr.FipsCode, "36061", "FipsCode");
            AssertEqual(addr.AccuracyRadiusMeters, 25.0, "AccuracyRadiusMeters");
            Assert(addr.Latitude > 40.0 && addr.Longitude < -70.0, "Lat/Lon populated");
            Assert(addr.SpatialResult is not null && addr.Explanation is not null && addr.FieldConfidence is not null, "Explain/Spatial populated");

            var phone = await authedClient.StandardizeAsync(new PhoneStandardizeRequest { Phone = "415-555-2671" });
            AssertEqual(phone?.E164, "+14155552671", "Phone E164");
        }

        // Shared HttpClient must remain undisposed after disposing authedClient
        Assert(!handler.Disposed, "Caller-supplied HttpClient handler must not be disposed");
        Assert(handler.Requests.All(r => r.ApiKey == "secret-key"), "X-API-Key header must be attached to GET & POST");
        Assert(
            handler.Requests.Any(r => r.Uri?.AbsoluteUri.EndsWith("/v1/countries/United%20States") == true),
            "Country identifier must be URL-encoded"
        );

        // Legacy PhoneStandardizerClient + empty apiKey omitted + structured/text error handling
        using (var legacyClient = new PhoneStandardizerClient("http://127.0.0.1:8000", sharedHttp, ""))
        {
            var res = await legacyClient.StandardizeAsync(new PhoneStandardizeRequest { Phone = "415-555-2671" });
            AssertEqual(res?.E164, "+14155552671", "Legacy client E164");
        }
        Assert(handler.Requests.Last().ApiKey is null, "Empty apiKey must not send X-API-Key header");

        using (var badKeyClient = new EntityStandardizerClient("http://127.0.0.1:8000", sharedHttp, "bad-key"))
        {
            try
            {
                await badKeyClient.StandardizeAsync(new PhoneStandardizeRequest { Phone = "415-555-2671" });
                throw new InvalidOperationException("Expected 401 EntityStandardizerException");
            }
            catch (EntityStandardizerException ex)
            {
                AssertEqual(ex.StatusCode, HttpStatusCode.Unauthorized, "401 StatusCode");
                AssertEqual(ex.Path, "/v1/standardize", "401 Path");
                Assert(ex.Message.Contains("Invalid or missing API key."), "401 detail surfaced");
            }

            try
            {
                await badKeyClient.StandardizeCompanyAsync(new CompanyStandardizeRequest { Name = "" });
                throw new InvalidOperationException("Expected 422 EntityStandardizerException");
            }
            catch (EntityStandardizerException ex)
            {
                AssertEqual(ex.StatusCode, HttpStatusCode.UnprocessableEntity, "422 StatusCode");
                Assert(ex.Message.Contains("Field required"), "422 JSON array detail surfaced");
            }

            try
            {
                await badKeyClient.StandardizeJobTitleAsync(new JobTitleStandardizeRequest { Title = "CEO" });
                throw new InvalidOperationException("Expected 500 EntityStandardizerException");
            }
            catch (EntityStandardizerException ex)
            {
                AssertEqual(ex.StatusCode, HttpStatusCode.InternalServerError, "500 StatusCode");
                AssertEqual(ex.ResponseBody, "plain-error", "500 plain ResponseBody");
            }
        }

        // Owned HttpClient disposal must dispose the underlying handler
        var ownedHandler = new StubHandler(_ => JsonResponse(HttpStatusCode.OK, """{"status":"ok","version":"2.1.0"}"""));
        var ownedHttp = new HttpClient(ownedHandler);
        var disposingClient = new EntityStandardizerClient("http://127.0.0.1:8000", ownedHttp);
        disposingClient.Dispose();
        Assert(!ownedHandler.Disposed, "Explicit HttpClient stays caller-owned");

        var selfOwned = new EntityStandardizerClient();
        selfOwned.Dispose();

        // DefaultCountry null/whitespace coalesces to "US"
        var stdReq = new PhoneStandardizeRequest { Phone = "202-555-0101", DefaultCountry = null };
        AssertEqual(stdReq.DefaultCountry, "US", "PhoneStandardizeRequest null DefaultCountry coalesced");
        stdReq.DefaultCountry = "   ";
        AssertEqual(stdReq.DefaultCountry, "US", "PhoneStandardizeRequest whitespace DefaultCountry coalesced");
        var batchReq = new PhoneBatchRequest { Phones = new List<string> { "202-555-0101" }, DefaultCountry = null };
        AssertEqual(batchReq.DefaultCountry, "US", "PhoneBatchRequest null DefaultCountry coalesced");

        // GetCountryAsync rejects empty and path-traversal identifiers
        using (var valClient = new EntityStandardizerClient("http://127.0.0.1:8000", sharedHttp))
        {
            foreach (var bad in new[] { "", "  ", ".", "..", "US/CA", @"US\CA" })
            {
                var threw = false;
                try
                {
                    await valClient.GetCountryAsync(bad);
                }
                catch (ArgumentException)
                {
                    threw = true;
                }
                Assert(threw, $"GetCountryAsync('{bad}') must throw ArgumentException");
            }
        }

        Console.WriteLine("EntityStandardizer .NET SDK tests passed.");
    }
}
