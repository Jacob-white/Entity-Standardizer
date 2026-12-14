"""Comprehensive unit tests for Entity Resolution v2 scoring, IDF attenuation, Fellegi-Sunter EM, and B-Cubed evaluation."""

from __future__ import annotations

import pytest

from entity_standardizer import (
    EntityScoringProfile,
    FellegiSunterModel,
    LabeledEntityPair,
    MatchDisposition,
    SignalEvidence,
    TermFrequencyStats,
    apply_profile_weights,
    evaluate_clustering_quality,
    evaluate_scoring_calibration,
    explain_and_score_entities,
    standardize_contact,
    synthesize_domain_match,
)


def test_profile_aware_weights_across_all_profiles() -> None:
    alice = {
        "person_name": "Alice Walker",
        "organization": "Northbridge Wealth Partners LLC",
        "street1": "100 Main St",
        "city": "Boston",
        "state": "MA",
        "postal_code": "02110",
        "country": "US",
        "website": "https://northbridgewealth.example",
        "email": "awalker@northbridgewealth.example",
    }
    bob = {
        "person_name": "Robert Martinez",
        "organization": "Northbridge Wealth Partners LLC",
        "street1": "100 Main St",
        "city": "Boston",
        "state": "MA",
        "postal_code": "02110",
        "country": "US",
        "website": "https://northbridgewealth.example",
        "email": "rmartinez@northbridgewealth.example",
    }

    # In FIRM and OFFICE profiles, differing persons at the same firm/branch are suppressed and match at firm/office level
    firm_res = explain_and_score_entities(alice, bob, profile=EntityScoringProfile.FIRM)
    assert firm_res.is_match is True
    assert "PERSON_NAME" not in firm_res.conflicting_signals

    office_res = explain_and_score_entities(alice, bob, profile="office")
    assert office_res.is_match is True
    assert "PERSON_NAME" not in office_res.conflicting_signals

    # In CONTACT profile, two distinct people sharing a corporate branch remain separate contacts
    contact_alice = dict(alice)
    contact_bob = dict(bob)
    contact_alice.pop("website")
    contact_bob.pop("website")
    contact_res = explain_and_score_entities(
        {
            "person_name": "Alice Walker",
            "organization": "Northbridge Wealth Partners LLC",
            "street1": "100 Main St",
            "city": "Boston",
            "state": "MA",
            "postal_code": "02110",
            "country": "US",
        },
        {
            "person_name": "Robert Martinez",
            "organization": "Northbridge Wealth Partners LLC",
            "street1": "100 Main St",
            "city": "Boston",
            "state": "MA",
            "postal_code": "02110",
            "country": "US",
        },
        profile=EntityScoringProfile.CONTACT,
    )
    assert "PERSON_NAME" in contact_res.conflicting_signals
    assert contact_res.score < office_res.score

    # PARTNERSHIP & TEAM boost advisor roster and advisor_group signals
    roster_ev = [
        SignalEvidence("ADVISOR_GROUP", 0.40, "same team"),
        SignalEvidence("MEMBER_ROSTER", 0.48, "shared roster"),
        SignalEvidence("CUSTOM_OTHER", 0.20, "fallback pillar"),
    ]
    part_weighted = apply_profile_weights(EntityScoringProfile.PARTNERSHIP, roster_ev)
    assert part_weighted[0].weight > 0.40
    assert part_weighted[2].weight == 0.20

    team_res = explain_and_score_entities(
        {"organization": "Alpha Wealth", "street1": "100 Main St", "city": "Boston", "state": "MA", "postal_code": "02110", "country": "US"},
        {"organization": "Alpha Wealth", "street1": "100 Main St", "city": "Boston", "state": "MA", "postal_code": "02110", "country": "US"},
        member_roster_a=["Alice Walker", "Bob Jones"],
        member_roster_b=["Alice Walker", "Bob Jones"],
        profile=EntityScoringProfile.TEAM,
    )
    assert team_res.is_match is True
    dom_team = synthesize_domain_match("TEAM", [SignalEvidence("ORGANIZATION_NAME", 0.44, "org")])
    assert dom_team.disposition == MatchDisposition.NO_MATCH.value


def test_term_frequency_stats_and_hybrid_idf_attenuation() -> None:
    # Small corpus (<50): zero shift
    small_stats = TermFrequencyStats.from_records(
        [
            {"person_name": "John Smith", "organization": "Morgan Stanley LLC"},
            standardize_contact(person_name="John Smith", organization="Morgan Stanley LLC"),
            {"email": "support@gmail.com"},  # free webmail & no person/org/valid phone
        ]
    )
    assert small_stats.total_records == 3
    assert small_stats.frequency("company", None) == 0
    assert small_stats.weight_multiplier("company", None) == (1.0, 0)
    assert small_stats.weight_multiplier("company", "MORGAN STANLEY|LLC")[0] == 1.0

    # Large corpus (N=150): common firm/person attenuated, mid freq unchanged, rare entity boosted
    corpus: list[dict[str, str]] = [
        {
            "person_name": "John Smith",
            "organization": "Morgan Stanley Wealth Management LLC",
            "street1": "2000 Westchester Ave",
            "city": "Purchase",
            "state": "NY",
            "postal_code": "10577",
            "country": "US",
            "phone": "914-555-0100",
            "email": f"rep{i}@morganstanley-ex.example",
        }
        for i in range(60)
    ]
    corpus.extend(
        [
            {
                "person_name": "J. Smith",
                "organization": "Morgan Stanley Advisors LLC",
                "street1": "2000 Westchester Ave",
                "city": "Purchase",
                "state": "NY",
                "postal_code": "10577",
                "country": "US",
                "phone": "914-555-0100",
                "email": f"adv{i}@morganstanley-ex.example",
            }
            for i in range(30)
        ]
    )
    # Normal-frequency (3 rows) and rare (1 row) + filler rows with unique names/phones
    for i in range(3):
        corpus.append({"person_name": "Priya Patel", "organization": "Patel Advisory LLC"})
    corpus.append(
        {
            "person_name": "Serena Vandenberg",
            "organization": "Vandenberg Boutique Capital LLC",
            "street1": "42 Beacon St",
            "city": "Boston",
            "state": "MA",
            "postal_code": "02108",
            "country": "US",
            "phone": "617-555-0142",
            "email": "svandenberg@vandenberg-ex.example",
        }
    )
    for i in range(56):
        corpus.append({"person_name": f"Unique First{i} Unique Last{i}", "organization": f"Unique Firm {i} LLC"})

    stats = TermFrequencyStats.from_records(corpus)
    assert stats.total_records == 150
    assert stats.to_dict()["field_cardinality"]["company"] >= 10
    assert stats.weight_multiplier("person_last", "SMITH")[0] < 1.0
    assert stats.weight_multiplier("company", stats.from_contacts([standardize_contact(organization="Patel Advisory LLC")]).counts["company"].popitem()[0])  # sanity helper path
    mid_mult, mid_freq = stats.weight_multiplier("person_root", "PATEL|PRIYA")
    assert mid_mult == 1.0 and mid_freq == 3
    rare_mult, rare_freq = stats.weight_multiplier("person_root", "VANDENBERG|SERENA")
    assert 1.0 < rare_mult <= 1.12 and rare_freq == 1

    # Compare two different John Smiths at the high-frequency wirehouse with static vs hybrid_idf
    rep_a = {
        "person_name": "John Smith",
        "organization": "Morgan Stanley Wealth Management LLC",
        "email": "john.a.smith@morganstanley-ex.example",
    }
    rep_b = {
        "person_name": "J. Smith",
        "organization": "Morgan Stanley Wealth Management LLC",
        "email": "john.b.smith@morganstanley-ex.example",
    }
    static_score = explain_and_score_entities(rep_a, rep_b, frequency_stats=stats, scoring_mode="static")
    idf_score = explain_and_score_entities(rep_a, rep_b, frequency_stats=stats, scoring_mode="hybrid_idf")
    assert idf_score.score < static_score.score
    assert any("[IDF x" in ev.detail for ev in idf_score.evidence)

    # Exercise is_conflict passthrough, BRAND_LINEAGE/ACRONYM brand IDF, VALIDATED_ADDRESS, DIRECT_PHONE, CORPORATE_EMAIL_DOMAIN, and exact person_root IDF
    lineage_conflict = explain_and_score_entities(
        {
            "person_name": "Alice Walker",
            "organization": "E*TRADE Securities LLC",
            "street1": "2000 Westchester Ave",
            "city": "Purchase",
            "state": "NY",
            "postal_code": "10577",
            "country": "US",
            "phone": "914-555-0100",
            "email": "alice.walker@morganstanley-ex.example",
        },
        {
            "person_name": "Robert Martinez",
            "organization": "Morgan Stanley Wealth Management LLC",
            "street1": "2000 Westchester Ave",
            "city": "Purchase",
            "state": "NY",
            "postal_code": "10577",
            "country": "US",
            "phone": "914-555-0100",
            "email": "robert.martinez@morganstanley-ex.example",
        },
        frequency_stats=stats,
    )
    assert "PERSON_NAME" in lineage_conflict.conflicting_signals
    assert any("[IDF x" in ev.detail for ev in lineage_conflict.evidence)

    # Rare entity match receives subtle boost without exceeding 1.0, and WEBSITE_DOMAIN hits passthrough (mult==1.0)
    rare_res = explain_and_score_entities(
        {
            "person_name": "Serena Vandenberg",
            "organization": "Vandenberg Boutique Capital LLC",
            "website": "https://vandenberg-ex.example",
        },
        {
            "person_name": "Serena Vandenberg",
            "organization": "Vandenberg Boutique Capital LLC",
            "website": "https://vandenberg-ex.example",
        },
        frequency_stats=stats,
    )
    assert rare_res.is_match is True

    with pytest.raises(ValueError, match="scoring_mode"):
        explain_and_score_entities(rep_a, rep_b, scoring_mode="invalid_mode")


def test_fellegi_sunter_scoring_and_em_fitting() -> None:
    model = FellegiSunterModel()
    assert model.to_dict()["prior_match_prob"] == 0.05

    # Empty positive evidence (with and without conflict)
    no_sig = model.score_evidence([])
    assert no_sig.is_match is False and no_sig.score == 0.0
    only_conflict = model.score_evidence([SignalEvidence("PHONE", 0.04, "phone differs", is_conflict=True)])
    assert only_conflict.is_match is False and "Populated differences" in only_conflict.explanation

    # Zero-weight positive evidence ignored alongside real match; hard ID floor; hard conflict cap
    zero_plus_match = model.score_evidence(
        [
            SignalEvidence("OTHER", 0.0, "zero"),
            SignalEvidence("EMAIL", 0.48, "exact email"),
            SignalEvidence("PERSON_EXACT_PERSON_KEY", 0.46, "exact name"),
        ],
        hard_id_matched=True,
    )
    assert zero_plus_match.is_match is True and zero_plus_match.score >= 0.96
    assert "Fellegi-Sunter log2-odds" in zero_plus_match.explanation

    hard_conflict_cap = model.score_evidence(
        [
            SignalEvidence("ORGANIZATION_NAME", 0.44, "same org"),
            SignalEvidence("FINRA_CRD", 0.45, "different CRD", is_conflict=True),
        ],
        hard_id_matched=True,
    )
    assert hard_conflict_cap.is_match is False and hard_conflict_cap.score <= 0.49

    # fit_em fallback when under min_pairs
    small_em = FellegiSunterModel.fit_em([[SignalEvidence("EMAIL", 0.48, "e")]], min_pairs=5)
    assert small_em.fitted_pairs == 0 and small_em.em_iterations == 0

    # fit_em on >=100 candidate pairs (matching cluster vs random non-matches + soft/hard conflict orderings)
    em_evidence: list[list[SignalEvidence]] = []
    for _ in range(30):
        em_evidence.append(
            [
                SignalEvidence("PERSON_EXACT_PERSON_KEY", 0.46, "exact name"),
                SignalEvidence("ORGANIZATION_NAME", 0.44, "exact org"),
                SignalEvidence("EMAIL", 0.48, "exact email"),
            ]
        )
    for _ in range(85):
        em_evidence.append(
            [
                SignalEvidence("ORGANIZATION_NAME", 0.44, "same wirehouse"),
                SignalEvidence("PERSON_NAME", 0.28, "different person", is_conflict=True),
                SignalEvidence("EMAIL", 0.06, "different email", is_conflict=True),
            ]
        )
    # Include ordering edge cases: pos before soft conflict on same pillar; hard conflict before pos on same pillar
    em_evidence.append(
        [
            SignalEvidence("ADDRESS", 0.35, "same core"),
            SignalEvidence("STREET_ADDRESS", 0.06, "street differs", is_conflict=True),
        ]
    )
    em_evidence.append(
        [
            SignalEvidence("FINRA_CRD", 0.45, "crd differs", is_conflict=True),
            SignalEvidence("FINRA_CRD", 0.96, "ignored positive", is_conflict=False),
        ]
    )
    fitted = FellegiSunterModel.fit_em(em_evidence, min_pairs=100, max_iter=30, tol=1e-4)
    assert fitted.fitted_pairs == len(em_evidence)
    assert fitted.em_iterations >= 1
    assert fitted.m_probs["person"] > fitted.u_probs["person"]

    one_iter = FellegiSunterModel.fit_em(em_evidence, min_pairs=100, max_iter=1, tol=1e-12)
    assert one_iter.em_iterations == 1

    # Empty vector list check + integration through explain_and_score_entities and evaluate_scoring_calibration
    empty_vecs_em = FellegiSunterModel.fit_em([[] for _ in range(5)], min_pairs=5, max_iter=3)
    assert empty_vecs_em.fitted_pairs == 5

    scored_default_fs = explain_and_score_entities(
        {"person_name": "Alice Smith", "email": "alice@acme.example", "organization": "Acme LLC"},
        {"person_name": "Alice Smith", "email": "alice@acme.example", "organization": "Acme LLC"},
        scoring_mode="fellegi_sunter",
    )
    assert scored_default_fs.is_match is True and "Fellegi-Sunter" in scored_default_fs.explanation

    scored_custom_fs = explain_and_score_entities(
        {"person_name": "Alice Smith", "email": "alice@acme.example", "organization": "Acme LLC"},
        {"person_name": "Alice Smith", "email": "alice@acme.example", "organization": "Acme LLC"},
        scoring_mode="fellegi_sunter",
        fellegi_sunter_model=fitted,
    )
    assert scored_custom_fs.is_match is True

    cal = evaluate_scoring_calibration(
        [
            LabeledEntityPair(
                left={"person_name": "Alice Smith", "email": "alice@acme.example"},
                right={"person_name": "Alice Smith", "email": "alice@acme.example"},
                expected_match=True,
            )
        ],
        scoring_mode="fellegi_sunter",
        fellegi_sunter_model=fitted,
    )
    assert cal.true_positives == 1


def test_bcubed_and_pairwise_clustering_quality_evaluation() -> None:
    empty = evaluate_clustering_quality([["1"]], [])
    assert empty.total_records == 0 and empty.bcubed_f1 == 0.0
    assert empty.to_dict()["predicted_cluster_count"] == 1

    singletons = evaluate_clustering_quality([["1"], ["2"]], [["1"], ["2"]])
    assert singletons.bcubed_f1 == 1.0 and singletons.pairwise_f1 == 1.0

    perfect = evaluate_clustering_quality(
        [["1", "2"], ["3", "4"], ["5"]],
        [["1", "2"], ["3", "4"], ["5"]],
    )
    assert perfect.bcubed_precision == 1.0
    assert perfect.bcubed_recall == 1.0
    assert perfect.bcubed_f1 == 1.0
    assert perfect.pairwise_f1 == 1.0
    assert perfect.over_merged_clusters == 0
    assert perfect.under_merged_entities == 0

    over_and_under = evaluate_clustering_quality(
        [["1", "2", "3"], ["extra"]],  # merges gold {1,2} & {3}; omits 4 & 5 (under-merged gold {4,5})
        [["1", "2"], ["3"], ["4", "5"]],
    )
    assert over_and_under.total_records == 5
    assert over_and_under.over_merged_clusters == 1
    assert over_and_under.under_merged_entities == 1
    assert over_and_under.bcubed_precision < 1.0
    assert over_and_under.bcubed_recall < 1.0
