"""Multi-Signal Partial-Match Candidate Scoring and Plain-English Match Explanation Engine."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from entity_standardizer.address.models import extract_street_core_key
from entity_standardizer.company import compare_companies, extract_company_acronym, resolve_brand_lineage
from entity_standardizer.dedup import compare_addresses, compare_phones
from entity_standardizer.group import score_member_rosters
from entity_standardizer.identifiers import compare_external_ids, standardize_crd
from entity_standardizer.joint import StandardizedContact, standardize_contact
from entity_standardizer.person import compare_persons
from entity_standardizer.web import compare_emails, compare_urls


class MatchDisposition(StrEnum):
    """Calibrated resolution tier produced by multi-signal entity scoring."""

    EXACT_MATCH = "EXACT_MATCH"
    STRONG_MATCH = "STRONG_MATCH"
    PROBABLE_MATCH = "PROBABLE_MATCH"
    POTENTIAL_MATCH = "POTENTIAL_MATCH"
    NO_MATCH = "NO_MATCH"


class EntityScoringProfile(StrEnum):
    """Domain-calibrated matching & review threshold presets."""

    FIRM = "FIRM"
    OFFICE = "OFFICE"
    CONTACT = "CONTACT"
    PARTNERSHIP = "PARTNERSHIP"
    TEAM = "TEAM"


_PROFILE_THRESHOLDS: dict[EntityScoringProfile, tuple[float, float]] = {
    EntityScoringProfile.FIRM: (0.72, 0.50),
    EntityScoringProfile.OFFICE: (0.70, 0.50),
    EntityScoringProfile.CONTACT: (0.70, 0.50),
    EntityScoringProfile.PARTNERSHIP: (0.70, 0.50),
    EntityScoringProfile.TEAM: (0.70, 0.50),
}

_ADDRESS_SIGNALS = frozenset(
    {
        "VALIDATED_ADDRESS",
        "STREET_CORE_AND_ZIP5",
        "POSTAL_ZIP5",
        "CITY_STATE",
        "STREET_ADDRESS",
        "ADDRESS",
        "SHARED_HUB_OR_CMRA_ADDRESS",
        "SAME_BUILDING_DIFFERENT_UNIT",
        "ADDRESS_UNIT",
    }
)
_PHONE_SIGNALS = frozenset(
    {"DIRECT_PHONE", "SHARED_BRANCH_SWITCHBOARD", "TOLL_FREE_PHONE", "PHONE", "FAX"}
)
_EMAIL_SIGNALS = frozenset({"EMAIL", "CORPORATE_EMAIL_DOMAIN"})


def _signal_pillar(signal: str) -> str:
    if signal in ("EXTERNAL_ID", "FINRA_CRD"):
        return "hard_id"
    if signal.startswith("PERSON_"):
        return "person"
    if signal.startswith(("ORG_", "ORGANIZATION_")):
        return "organization"
    if signal == "ADVISOR_GROUP":
        return "advisor_group"
    if signal in ("MEMBER_ROSTER", "PARTIAL_MEMBER_ROSTER"):
        return "roster"
    if signal in _ADDRESS_SIGNALS:
        return "address"
    if signal in _PHONE_SIGNALS:
        return "phone"
    if signal in _EMAIL_SIGNALS:
        return "email"
    if signal == "WEBSITE_DOMAIN":
        return "website"
    return "other"


_PROFILE_MULTIPLIERS: dict[EntityScoringProfile, dict[str, tuple[float, float]]] = {
    EntityScoringProfile.FIRM: {
        "organization": (1.25, 1.50),
        "website": (1.20, 1.00),
        "email": (1.10, 0.25),
        "person": (0.30, 0.00),
        "address": (0.90, 0.50),
        "phone": (0.85, 0.25),
    },
    EntityScoringProfile.OFFICE: {
        "address": (1.30, 1.80),
        "organization": (1.15, 1.40),
        "phone": (1.10, 0.60),
        "person": (0.35, 0.00),
        "email": (0.70, 0.25),
    },
    EntityScoringProfile.CONTACT: {
        "person": (1.15, 1.25),
        "email": (1.10, 1.10),
        "phone": (1.05, 1.00),
        "organization": (0.95, 0.85),
        "address": (0.90, 0.80),
    },
    EntityScoringProfile.PARTNERSHIP: {
        "roster": (1.25, 1.00),
        "advisor_group": (1.25, 1.25),
        "organization": (1.10, 1.20),
        "address": (1.10, 0.80),
        "person": (0.75, 0.25),
    },
    EntityScoringProfile.TEAM: {
        "roster": (1.25, 1.00),
        "advisor_group": (1.25, 1.20),
        "organization": (1.05, 1.10),
        "address": (1.15, 0.85),
        "person": (0.75, 0.25),
    },
}


def apply_profile_weights(
    profile: str | EntityScoringProfile,
    evidence: Sequence[SignalEvidence],
) -> list[SignalEvidence]:
    """Adjust signal weights and suppress non-applicable conflicts for a domain scoring profile."""
    prof = profile if isinstance(profile, EntityScoringProfile) else EntityScoringProfile(str(profile).upper())
    profile_map = _PROFILE_MULTIPLIERS[prof]
    adjusted: list[SignalEvidence] = []
    for ev in evidence:
        pos_m, neg_m = profile_map.get(_signal_pillar(ev.signal), (1.0, 1.0))
        mult = neg_m if ev.is_conflict else pos_m
        if mult <= 0.0:
            continue
        adjusted.append(
            SignalEvidence(
                ev.signal,
                min(0.99, round(ev.weight * mult, 4)),
                ev.detail,
                is_conflict=ev.is_conflict,
            )
        )
    return adjusted


def synthesize_domain_match(
    profile: str | EntityScoringProfile,
    evidence: Sequence[SignalEvidence],
    *,
    hard_id_matched: bool = False,
) -> ScoredEntityMatch:
    """Score & explain an entity pair using a canonical domain profile ('FIRM', 'OFFICE', 'CONTACT', 'PARTNERSHIP', 'TEAM')."""
    prof = profile if isinstance(profile, EntityScoringProfile) else EntityScoringProfile(str(profile).upper())
    m_thr, p_thr = _PROFILE_THRESHOLDS[prof]
    weighted = apply_profile_weights(prof, evidence)
    return synthesize_scored_match(
        weighted,
        match_threshold=m_thr,
        potential_threshold=p_thr,
        hard_id_matched=hard_id_matched,
    )


@dataclass(slots=True)
class SignalEvidence:
    """Single standardized signal contribution (corroborating or conflicting) toward an entity pair score."""

    signal: str
    weight: float
    detail: str
    is_conflict: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize signal evidence to a JSON-compatible dictionary."""
        return {
            "signal": self.signal,
            "weight": round(self.weight, 4),
            "detail": self.detail,
            "is_conflict": self.is_conflict,
        }


@dataclass(slots=True)
class ScoredEntityMatch:
    """Calibrated multi-signal entity match & partial-candidate evaluation with plain-English explanation."""

    is_match: bool
    is_potential_match: bool
    score: float
    score_100: float
    disposition: str
    matched_signal_count: int
    matched_signals: tuple[str, ...]
    conflicting_signals: tuple[str, ...]
    explanation: str
    evidence: tuple[SignalEvidence, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the scored entity match result to a JSON-compatible dictionary."""
        return {
            "is_match": self.is_match,
            "is_potential_match": self.is_potential_match,
            "score": round(self.score, 4),
            "score_100": round(self.score_100, 2),
            "disposition": self.disposition,
            "matched_signal_count": self.matched_signal_count,
            "matched_signals": list(self.matched_signals),
            "conflicting_signals": list(self.conflicting_signals),
            "explanation": self.explanation,
            "evidence": [ev.to_dict() for ev in self.evidence],
        }


def _bump_count(counts: dict[str, dict[str, int]], field_name: str, key: str | None) -> None:
    if key:
        bucket = counts[field_name]
        bucket[key] = bucket.get(key, 0) + 1


@dataclass(slots=True)
class TermFrequencyStats:
    """Prior-smoothed corpus frequency statistics for IDF attenuation of common names, firms, and addresses."""

    total_records: int = 0
    counts: dict[str, dict[str, int]] = field(default_factory=dict)
    prior_corpus_size: int = 50
    min_attenuate_count: int = 4
    min_multiplier: float = 0.35
    max_multiplier: float = 1.12

    @classmethod
    def from_contacts(
        cls,
        contacts: Iterable[StandardizedContact],
        *,
        prior_corpus_size: int = 50,
        min_attenuate_count: int = 4,
        min_multiplier: float = 0.35,
        max_multiplier: float = 1.12,
    ) -> TermFrequencyStats:
        """Build frequency statistics over an iterable of StandardizedContact instances."""
        counts: dict[str, dict[str, int]] = defaultdict(dict)
        total = 0
        for c in contacts:
            total += 1
            if c.person and c.person.is_valid:
                _bump_count(counts, "person_root", c.person.person_root_key)
                _bump_count(counts, "person_last", c.person.last_name)
            if c.organization and c.organization.is_valid:
                _bump_count(counts, "company", c.organization.company_key)
                _bump_count(counts, "brand", c.organization.brand_key)
            _bump_count(counts, "address", c.address.normalized_address_key)
            _bump_count(counts, "building", c.address.building_key)
            if c.email and c.email.is_valid and not c.email.is_free_provider:
                _bump_count(counts, "email_domain", c.email.domain)
            if c.phone.is_valid:
                _bump_count(counts, "phone", c.phone.e164)
        return cls(
            total_records=total,
            counts=dict(counts),
            prior_corpus_size=prior_corpus_size,
            min_attenuate_count=min_attenuate_count,
            min_multiplier=min_multiplier,
            max_multiplier=max_multiplier,
        )

    @classmethod
    def from_records(
        cls,
        records: Iterable[StandardizedContact | Mapping[str, Any]],
        *,
        prior_corpus_size: int = 50,
        min_attenuate_count: int = 4,
        min_multiplier: float = 0.35,
        max_multiplier: float = 1.12,
    ) -> TermFrequencyStats:
        """Build frequency statistics from raw contact dictionaries or StandardizedContact objects."""
        contacts = [
            r if isinstance(r, StandardizedContact) else standardize_contact(**dict(r))
            for r in records
        ]
        return cls.from_contacts(
            contacts,
            prior_corpus_size=prior_corpus_size,
            min_attenuate_count=min_attenuate_count,
            min_multiplier=min_multiplier,
            max_multiplier=max_multiplier,
        )

    def frequency(self, field_name: str, key: str | None) -> int:
        """Return observed count of `key` in `field_name` (or 0 when absent)."""
        if not key:
            return 0
        return self.counts.get(field_name, {}).get(key, 0)

    def weight_multiplier(self, field_name: str, key: str | None) -> tuple[float, int]:
        """Return `(idf_multiplier, observed_count)` attenuated for high-frequency values and boosted for rare ones."""
        if not key:
            return 1.0, 0
        freq = self.frequency(field_name, key)
        if self.total_records < self.prior_corpus_size:
            return 1.0, freq
        if freq <= 2 and self.total_records >= 100:
            boost = min(
                self.max_multiplier,
                round(1.0 + 0.04 * math.log10(self.total_records / max(1, freq)), 4),
            )
            return boost, freq
        if freq < self.min_attenuate_count:
            return 1.0, freq
        eff_n = float(self.total_records + self.prior_corpus_size)
        prev = freq / eff_n
        idf_ratio = math.log((eff_n + 1.0) / (freq + 1.0)) / math.log((eff_n + 1.0) / 2.0)
        mult = round(max(self.min_multiplier, min(1.0, idf_ratio * (1.0 - 0.5 * prev))), 4)
        return mult, freq

    def to_dict(self) -> dict[str, Any]:
        """Serialize corpus cardinality summary to a JSON-compatible dictionary."""
        return {
            "total_records": self.total_records,
            "prior_corpus_size": self.prior_corpus_size,
            "min_attenuate_count": self.min_attenuate_count,
            "field_cardinality": {k: len(v) for k, v in self.counts.items()},
        }


_DEFAULT_M_PROBS: dict[str, float] = {
    "hard_id": 0.98,
    "email": 0.88,
    "person": 0.90,
    "organization": 0.85,
    "address": 0.82,
    "phone": 0.80,
    "website": 0.78,
    "roster": 0.85,
    "advisor_group": 0.82,
    "other": 0.75,
}
_DEFAULT_U_PROBS: dict[str, float] = {
    "hard_id": 0.0005,
    "email": 0.002,
    "person": 0.015,
    "organization": 0.04,
    "address": 0.01,
    "phone": 0.012,
    "website": 0.02,
    "roster": 0.005,
    "advisor_group": 0.01,
    "other": 0.05,
}


def _finalize_scored_match(
    pos_ev: list[SignalEvidence],
    neg_ev: list[SignalEvidence],
    evidence: Sequence[SignalEvidence],
    final_score: float,
    match_threshold: float,
    potential_threshold: float,
    *,
    explain_suffix: str = "",
) -> ScoredEntityMatch:
    score_100 = round(100.0 * final_score, 2)
    is_match = final_score >= match_threshold
    is_potential = (not is_match) and (final_score >= potential_threshold)

    if is_match and final_score >= 0.95:
        disp = MatchDisposition.EXACT_MATCH.value
    elif is_match and final_score >= 0.85:
        disp = MatchDisposition.STRONG_MATCH.value
    elif is_match:
        disp = MatchDisposition.PROBABLE_MATCH.value
    elif is_potential:
        disp = MatchDisposition.POTENTIAL_MATCH.value
    else:
        disp = MatchDisposition.NO_MATCH.value

    pos_sigs = tuple(e.signal for e in pos_ev)
    neg_sigs = tuple(e.signal for e in neg_ev)
    sig_cnt = len(pos_sigs)
    pos_text = "; ".join(e.detail for e in pos_ev)

    if is_match:
        expl = f"Matched (score {score_100:.1f}/100 on {sig_cnt} signal{'s' if sig_cnt != 1 else ''}): {pos_text}."
        if neg_ev:
            expl += " Populated differences: " + "; ".join(e.detail for e in neg_ev) + "."
    elif is_potential:
        expl = f"Potential partial match (score {score_100:.1f}/100 on {sig_cnt} signal{'s' if sig_cnt != 1 else ''}): {pos_text}."
        if neg_ev:
            expl += " Does not fully match on: " + "; ".join(e.detail for e in neg_ev) + "."
    else:
        expl = f"Below threshold (score {score_100:.1f}/100 on {sig_cnt} signal{'s' if sig_cnt != 1 else ''}): {pos_text}."
        if neg_ev:
            expl += " Conflicts: " + "; ".join(e.detail for e in neg_ev) + "."
    if explain_suffix:
        expl += explain_suffix

    return ScoredEntityMatch(
        is_match=is_match,
        is_potential_match=is_potential,
        score=final_score,
        score_100=score_100,
        disposition=disp,
        matched_signal_count=sig_cnt,
        matched_signals=pos_sigs,
        conflicting_signals=neg_sigs,
        explanation=expl,
        evidence=tuple(evidence),
    )


@dataclass(slots=True)
class FellegiSunterModel:
    """Fellegi-Sunter log-odds Bayes-factor entity scoring model with optional unsupervised EM parameter fitting."""

    prior_match_prob: float = 0.05
    m_probs: dict[str, float] = field(default_factory=lambda: dict(_DEFAULT_M_PROBS))
    u_probs: dict[str, float] = field(default_factory=lambda: dict(_DEFAULT_U_PROBS))
    fitted_pairs: int = 0
    em_iterations: int = 0

    def score_evidence(
        self,
        evidence: Sequence[SignalEvidence],
        *,
        match_threshold: float = 0.70,
        potential_threshold: float = 0.50,
        hard_id_matched: bool = False,
    ) -> ScoredEntityMatch:
        """Compute posterior match probability via Fellegi-Sunter log2-odds over signal evidence."""
        pos_ev = [e for e in evidence if not e.is_conflict and e.weight > 0.0]
        neg_ev = [e for e in evidence if e.is_conflict]
        if not pos_ev:
            expl = "No matching standardized signals."
            if neg_ev:
                expl += " Populated differences: " + "; ".join(e.detail for e in neg_ev) + "."
            return ScoredEntityMatch(
                is_match=False,
                is_potential_match=False,
                score=0.0,
                score_100=0.0,
                disposition=MatchDisposition.NO_MATCH.value,
                matched_signal_count=0,
                matched_signals=(),
                conflicting_signals=tuple(e.signal for e in neg_ev),
                explanation=expl,
                evidence=tuple(evidence),
            )

        prior = min(0.95, max(0.001, self.prior_match_prob))
        log_odds = math.log2(prior / (1.0 - prior))
        for ev in evidence:
            if not ev.is_conflict and ev.weight <= 0.0:
                continue
            p = _signal_pillar(ev.signal)
            m = min(0.999, max(0.01, self.m_probs.get(p, 0.75)))
            u = min(0.99, max(0.0001, self.u_probs.get(p, 0.05)))
            if not ev.is_conflict:
                strength = min(1.0, max(0.1, ev.weight / 0.45))
                log_odds += strength * math.log2(m / u)
            else:
                strength = min(1.5, max(0.25, abs(ev.weight) / 0.25))
                log_odds += strength * math.log2((1.0 - m) / (1.0 - u))

        clamped_lo = max(-30.0, min(30.0, log_odds))
        prob = 1.0 / (1.0 + 2.0 ** (-clamped_lo))
        has_hard_conflict = max((abs(e.weight) for e in neg_ev), default=0.0) >= 0.34
        if has_hard_conflict:
            prob = min(prob, 0.49)
        elif hard_id_matched:
            prob = max(prob, 0.96)
        prob = round(max(0.0, min(1.0 if hard_id_matched else 0.99, prob)), 4)

        return _finalize_scored_match(
            pos_ev,
            neg_ev,
            evidence,
            prob,
            match_threshold,
            potential_threshold,
            explain_suffix=f" [Fellegi-Sunter log2-odds={log_odds:.2f}]",
        )

    @classmethod
    def fit_em(
        cls,
        evidence_lists: Sequence[Sequence[SignalEvidence]],
        *,
        min_pairs: int = 100,
        max_iter: int = 25,
        tol: float = 1e-4,
    ) -> FellegiSunterModel:
        """Fit per-pillar `(m, u)` agreement probabilities and prior via EM over unlabeled candidate pairs."""
        if len(evidence_lists) < min_pairs:
            return cls()

        vectors: list[dict[str, int]] = []
        active_pillars: set[str] = set()
        for ev_seq in evidence_lists:
            vec: dict[str, int] = {}
            hard_neg: set[str] = set()
            for ev in ev_seq:
                p = _signal_pillar(ev.signal)
                active_pillars.add(p)
                if ev.is_conflict:
                    if abs(ev.weight) >= 0.34:
                        hard_neg.add(p)
                        vec[p] = 0
                    elif p not in vec:
                        vec[p] = 0
                elif p not in hard_neg:
                    vec[p] = 1
            vectors.append(vec)

        pillars = sorted(active_pillars)
        lam = 0.08
        m_p = {p: _DEFAULT_M_PROBS.get(p, 0.75) for p in pillars}
        u_p = {p: _DEFAULT_U_PROBS.get(p, 0.05) for p in pillars}
        iters = 0
        for iters in range(1, max_iter + 1):
            g_sum = 0.0
            m_hits: dict[str, float] = defaultdict(float)
            m_tot: dict[str, float] = defaultdict(float)
            u_hits: dict[str, float] = defaultdict(float)
            u_tot: dict[str, float] = defaultdict(float)
            for vec in vectors:
                log_m = math.log(lam)
                log_u = math.log(1.0 - lam)
                for p, agree in vec.items():
                    mp, up = m_p[p], u_p[p]
                    log_m += math.log(mp if agree else (1.0 - mp))
                    log_u += math.log(up if agree else (1.0 - up))
                diff = max(-40.0, min(40.0, log_u - log_m))
                gamma = 1.0 / (1.0 + math.exp(diff))
                g_sum += gamma
                for p, agree in vec.items():
                    m_tot[p] += gamma
                    u_tot[p] += 1.0 - gamma
                    if agree:
                        m_hits[p] += gamma
                        u_hits[p] += 1.0 - gamma
            new_lam = min(0.90, max(0.01, g_sum / len(vectors)))
            max_delta = abs(new_lam - lam)
            lam = new_lam
            for p in pillars:
                new_m = min(0.995, max(0.55, (m_hits[p] + 0.5) / (m_tot[p] + 1.0)))
                new_u = min(0.45, max(0.0005, (u_hits[p] + 0.05) / (u_tot[p] + 1.0)))
                max_delta = max(max_delta, abs(new_m - m_p[p]), abs(new_u - u_p[p]))
                m_p[p] = new_m
                u_p[p] = new_u
            if max_delta < tol:
                break

        full_m = dict(_DEFAULT_M_PROBS)
        full_u = dict(_DEFAULT_U_PROBS)
        for p in pillars:
            full_m[p] = round(m_p[p], 4)
            full_u[p] = round(u_p[p], 4)
        return cls(
            prior_match_prob=round(lam, 4),
            m_probs=full_m,
            u_probs=full_u,
            fitted_pairs=len(evidence_lists),
            em_iterations=iters,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize fitted Fellegi-Sunter model parameters to a JSON-compatible dictionary."""
        return {
            "prior_match_prob": self.prior_match_prob,
            "m_probs": dict(self.m_probs),
            "u_probs": dict(self.u_probs),
            "fitted_pairs": self.fitted_pairs,
            "em_iterations": self.em_iterations,
        }


def synthesize_scored_match(
    evidence: Sequence[SignalEvidence],
    *,
    match_threshold: float = 0.70,
    potential_threshold: float = 0.50,
    hard_id_matched: bool = False,
) -> ScoredEntityMatch:
    """Combine independent positive/conflicting signal weights via noisy-OR into a calibrated score & explanation."""
    pos_ev = [e for e in evidence if not e.is_conflict and e.weight > 0.0]
    neg_ev = [e for e in evidence if e.is_conflict]

    if not pos_ev:
        expl = "No matching standardized signals."
        if neg_ev:
            expl += " Populated differences: " + "; ".join(e.detail for e in neg_ev) + "."
        return ScoredEntityMatch(
            is_match=False,
            is_potential_match=False,
            score=0.0,
            score_100=0.0,
            disposition=MatchDisposition.NO_MATCH.value,
            matched_signal_count=0,
            matched_signals=(),
            conflicting_signals=tuple(e.signal for e in neg_ev),
            explanation=expl,
            evidence=tuple(evidence),
        )

    complement = 1.0
    for ev in pos_ev:
        clamped = min(0.99, max(0.0, ev.weight))
        complement *= 1.0 - clamped
    raw_pos = 1.0 - complement

    max_neg = max((abs(e.weight) for e in neg_ev), default=0.0)
    has_hard_conflict = max_neg >= 0.34
    penalty_cap = 0.55 if has_hard_conflict else 0.28
    penalty = min(penalty_cap, sum(abs(e.weight) for e in neg_ev))
    if hard_id_matched and not has_hard_conflict:
        final_score = round(min(1.0, max(0.96, raw_pos - 0.25 * penalty)), 4)
    else:
        final_score = round(max(0.0, min(0.98, raw_pos - penalty)), 4)

    return _finalize_scored_match(pos_ev, neg_ev, evidence, final_score, match_threshold, potential_threshold)


def _coerce_contact(item: StandardizedContact | dict[str, Any]) -> StandardizedContact:
    if isinstance(item, StandardizedContact):
        return item
    return standardize_contact(**item)


def _apply_idf_adjustment(
    ev: Sequence[SignalEvidence],
    stats: TermFrequencyStats,
    ca: StandardizedContact,
    cb: StandardizedContact,
) -> list[SignalEvidence]:
    out: list[SignalEvidence] = []
    for item in ev:
        if item.is_conflict:
            out.append(item)
            continue
        pillar = _signal_pillar(item.signal)
        mult, freq = 1.0, 0
        if pillar == "person":
            pa_root = getattr(ca.person, "person_root_key", None)
            pb_root = getattr(cb.person, "person_root_key", None)
            if pa_root == pb_root:
                mult, freq = stats.weight_multiplier("person_root", pa_root)
            else:
                mult, freq = stats.weight_multiplier("person_last", getattr(ca.person, "last_name", None))
        elif pillar == "organization":
            if item.signal == "ORGANIZATION_NAME":
                mult, freq = stats.weight_multiplier("company", getattr(ca.organization, "company_key", None))
            else:
                mult, freq = stats.weight_multiplier("brand", getattr(ca.organization, "brand_key", None))
        elif pillar == "address" and item.signal == "VALIDATED_ADDRESS":
            mult, freq = stats.weight_multiplier("address", ca.address.normalized_address_key)
        elif pillar == "phone" and item.signal == "DIRECT_PHONE":
            mult, freq = stats.weight_multiplier("phone", ca.phone.e164)
        elif pillar == "email" and item.signal == "CORPORATE_EMAIL_DOMAIN":
            mult, freq = stats.weight_multiplier("email_domain", getattr(ca.email, "domain", None))
        if mult != 1.0:
            new_w = min(0.99, round(item.weight * mult, 4))
            out.append(
                SignalEvidence(
                    item.signal,
                    new_w,
                    f"{item.detail} [IDF x{mult:.2f}, freq={freq}/{stats.total_records}]",
                    is_conflict=False,
                )
            )
        else:
            out.append(item)
    return out


_VALID_SCORING_MODES = ("hybrid_idf", "fellegi_sunter", "static")


def explain_and_score_entities(
    entity_a: StandardizedContact | dict[str, Any],
    entity_b: StandardizedContact | dict[str, Any],
    *,
    external_id_a: str | None = None,
    external_id_b: str | None = None,
    crd_a: str | None = None,
    crd_b: str | None = None,
    member_roster_a: Iterable[str] | None = None,
    member_roster_b: Iterable[str] | None = None,
    switchboard_phones: Iterable[str] | None = None,
    match_threshold: float = 0.70,
    potential_threshold: float = 0.50,
    profile: str | EntityScoringProfile | None = None,
    frequency_stats: TermFrequencyStats | None = None,
    scoring_mode: str = "hybrid_idf",
    fellegi_sunter_model: FellegiSunterModel | None = None,
) -> ScoredEntityMatch:
    """Evaluate all standardized pillars, lineage/acronyms, street cores, and rosters to score & explain a pair."""
    if scoring_mode not in _VALID_SCORING_MODES:
        raise ValueError(f"Unsupported scoring_mode={scoring_mode!r}; expected one of {_VALID_SCORING_MODES}.")
    ca = _coerce_contact(entity_a)
    cb = _coerce_contact(entity_b)
    ev: list[SignalEvidence] = []
    hard_id = False

    # 1. External CRM ID & Regulatory CRD
    if external_id_a and external_id_b:
        id_cmp = compare_external_ids(external_id_a, external_id_b)
        if id_cmp.is_match:
            hard_id = True
            ev.append(SignalEvidence("EXTERNAL_ID", 0.97, f"matching external ID ({id_cmp.id_b.canonical_id})"))
        elif id_cmp.id_a.is_valid and id_cmp.id_b.is_valid:
            ev.append(
                SignalEvidence(
                    "EXTERNAL_ID",
                    0.06,
                    f"external ID differs ({id_cmp.id_a.canonical_id} vs {id_cmp.id_b.canonical_id})",
                    is_conflict=True,
                )
            )

    scrd_a = standardize_crd(crd_a) if crd_a else None
    scrd_b = standardize_crd(crd_b) if crd_b else None
    if scrd_a and scrd_b and scrd_a.is_valid and scrd_b.is_valid:
        if scrd_a.canonical_id == scrd_b.canonical_id:
            hard_id = True
            ev.append(SignalEvidence("FINRA_CRD", 0.96, f"exact FINRA CRD ({scrd_a.canonical_id})"))
        else:
            ev.append(
                SignalEvidence(
                    "FINRA_CRD",
                    0.45,
                    f"FINRA CRD differs ({scrd_a.canonical_id} vs {scrd_b.canonical_id})",
                    is_conflict=True,
                )
            )

    # 2. Person Name (Exact / Root / Multi-Root Diminutive / Edit-1 / Initial / Mononym)
    if ca.person and cb.person and ca.person.is_valid and cb.person.is_valid:
        p_cmp = compare_persons(ca.person, cb.person)
        if p_cmp.is_match:
            w_p = 0.46 if p_cmp.score >= 0.95 else (0.38 if p_cmp.score >= 0.89 else 0.30)
            ev.append(
                SignalEvidence(
                    f"PERSON_{p_cmp.match_type}",
                    w_p,
                    f"person name matches via {p_cmp.match_type} ('{ca.person.full_name}' == '{cb.person.full_name}')",
                )
            )
        elif p_cmp.match_type == "GENERATIONAL_SUFFIX_CONFLICT":
            ev.append(
                SignalEvidence(
                    "PERSON_NAME",
                    0.34,
                    f"generational suffix differs ('{ca.person.full_name}' vs '{cb.person.full_name}')",
                    is_conflict=True,
                )
            )
        elif p_cmp.match_type == "INVALID_INPUT":
            same_given = ca.person.root_first_name == cb.person.root_first_name
            both_mononym = not ca.person.last_name and not cb.person.last_name
            if both_mononym and same_given:
                ev.append(
                    SignalEvidence(
                        "PERSON_MONONYM_MATCH",
                        0.30,
                        f"mononym matches ('{ca.person.full_name}')",
                    )
                )
            elif not same_given:
                ev.append(
                    SignalEvidence(
                        "PERSON_NAME",
                        0.22,
                        f"person name differs ('{ca.person.full_name}' vs '{cb.person.full_name}')",
                        is_conflict=True,
                    )
                )
        else:
            if len(ca.person.first_name) >= 2 and len(cb.person.first_name) >= 2:
                w_p_conflict = 0.28
            elif ca.person.first_name[0] != cb.person.first_name[0]:
                w_p_conflict = 0.22
            else:
                w_p_conflict = 0.12
            ev.append(
                SignalEvidence(
                    "PERSON_NAME",
                    w_p_conflict,
                    f"person name differs ('{ca.person.full_name}' vs '{cb.person.full_name}')",
                    is_conflict=True,
                )
            )

    # 3. Organization / Brand / M&A Lineage / Acronym
    same_org = False
    if ca.organization and cb.organization and ca.organization.is_valid and cb.organization.is_valid:
        o_cmp = compare_companies(ca.organization, cb.organization)
        if o_cmp.is_match:
            same_org = True
            if o_cmp.match_type == "BRAND_LINEAGE_MATCH":
                fam = resolve_brand_lineage(ca.organization)
                ev.append(
                    SignalEvidence(
                        "ORG_BRAND_LINEAGE",
                        0.38,
                        f"affiliated M&A brand family {fam} ('{ca.organization.legal_name}' <-> '{cb.organization.legal_name}')",
                    )
                )
            elif o_cmp.match_type == "ACRONYM_MATCH":
                acr = extract_company_acronym(ca.organization)
                ev.append(
                    SignalEvidence(
                        "ORG_ACRONYM",
                        0.34,
                        f"organization acronym {acr} ('{ca.organization.legal_name}' <-> '{cb.organization.legal_name}')",
                    )
                )
            else:
                w_o = 0.44 if o_cmp.score >= 0.94 else 0.36
                ev.append(
                    SignalEvidence(
                        "ORGANIZATION_NAME",
                        w_o,
                        f"organization matches via {o_cmp.match_type} ('{ca.organization.legal_name}' == '{cb.organization.legal_name}')",
                    )
                )
        else:
            ev.append(
                SignalEvidence(
                    "ORGANIZATION_NAME",
                    0.08,
                    f"organization differs ('{ca.organization.legal_name}' vs '{cb.organization.legal_name}')",
                    is_conflict=True,
                )
            )

    # 4. Validated Address / Building / Directionless Street Core / Locality
    aa, ab = ca.address, cb.address
    if aa.normalized_address_key and ab.normalized_address_key:
        a_cmp = compare_addresses(aa, ab)
        if a_cmp.is_match:
            if (
                aa.is_registered_agent_hub
                or aa.is_cmra
                or ab.is_registered_agent_hub
                or ab.is_cmra
            ):
                ev.append(
                    SignalEvidence(
                        "SHARED_HUB_OR_CMRA_ADDRESS",
                        0.10,
                        f"shared registered agent hub or CMRA address ({aa.street1}, {aa.city}, {aa.state})",
                    )
                )
            else:
                w_a = 0.42 if a_cmp.score >= 0.96 else 0.36
                ev.append(
                    SignalEvidence(
                        "VALIDATED_ADDRESS",
                        w_a,
                        f"address matches via {a_cmp.match_type} ({aa.street1}, {aa.city}, {aa.state} {aa.postal_code})",
                    )
                )
        elif a_cmp.match_type == "DIFFERENT_UNIT_SAME_BUILDING":
            ev.append(
                SignalEvidence(
                    "SAME_BUILDING_DIFFERENT_UNIT",
                    0.12,
                    f"same building with differing secondary units ('{aa.secondary_unit}' vs '{ab.secondary_unit}')",
                )
            )
            ev.append(
                SignalEvidence(
                    "ADDRESS_UNIT",
                    0.10,
                    f"secondary unit differs ('{aa.secondary_unit}' vs '{ab.secondary_unit}')",
                    is_conflict=True,
                )
            )
        else:
            core_a = extract_street_core_key(f"{aa.street1} {aa.street2}".strip())
            core_b = extract_street_core_key(f"{ab.street1} {ab.street2}".strip())
            z5_a = (aa.postal_code or "")[:5]
            z5_b = (ab.postal_code or "")[:5]
            if core_a and core_a == core_b and z5_a and z5_a == z5_b:
                ev.append(
                    SignalEvidence(
                        "STREET_CORE_AND_ZIP5",
                        0.35,
                        f"matching street core '{core_a}' in ZIP {z5_a} ('{aa.street1}' <-> '{ab.street1}')",
                    )
                )
            elif z5_a and z5_a == z5_b:
                ev.append(SignalEvidence("POSTAL_ZIP5", 0.18, f"same 5-digit ZIP ({z5_a})"))
                ev.append(
                    SignalEvidence(
                        "STREET_ADDRESS",
                        0.05,
                        f"street differs ('{aa.street1}' vs '{ab.street1}')",
                        is_conflict=True,
                    )
                )
            elif aa.state and aa.state == ab.state and (aa.postal_city or aa.city) == (ab.postal_city or ab.city):
                ev.append(SignalEvidence("CITY_STATE", 0.15, f"same city/state ({aa.city}, {aa.state})"))
                ev.append(
                    SignalEvidence(
                        "STREET_ADDRESS",
                        0.06,
                        f"street differs ('{aa.street1}' vs '{ab.street1}')",
                        is_conflict=True,
                    )
                )
            else:
                ev.append(
                    SignalEvidence(
                        "ADDRESS",
                        0.08,
                        f"address differs ('{aa.street1}, {aa.city}, {aa.state}' vs '{ab.street1}, {ab.city}, {ab.state}')",
                        is_conflict=True,
                    )
                )

    # 5. Phone (with Toll-Free & Shared Local Switchboard Guards) & Fax
    switchboard_set = frozenset(switchboard_phones) if switchboard_phones else frozenset()
    if ca.phone.is_valid and cb.phone.is_valid:
        ph_cmp = compare_phones(ca.phone, cb.phone)
        if ph_cmp.is_exact_match or ph_cmp.is_extension_variant:
            if ca.phone.is_toll_free or cb.phone.is_toll_free:
                ev.append(SignalEvidence("TOLL_FREE_PHONE", 0.10, f"shared toll-free phone ({ca.phone.e164})"))
            elif ca.phone.e164 in switchboard_set or cb.phone.e164 in switchboard_set:
                ev.append(
                    SignalEvidence(
                        "SHARED_BRANCH_SWITCHBOARD",
                        0.10,
                        f"shared branch switchboard phone ({ca.phone.e164})",
                    )
                )
            else:
                ev.append(SignalEvidence("DIRECT_PHONE", 0.38, f"matching local phone ({ca.phone.e164})"))
        else:
            ev.append(
                SignalEvidence(
                    "PHONE",
                    0.04,
                    f"phone differs ({ca.phone.e164} vs {cb.phone.e164})",
                    is_conflict=True,
                )
            )

    if ca.fax and cb.fax and ca.fax.is_valid and cb.fax.is_valid and ca.fax.e164 == cb.fax.e164:
        ev.append(SignalEvidence("FAX", 0.30, f"matching fax ({ca.fax.e164})"))

    # 6. Email & Website Domain
    if ca.email and cb.email and ca.email.is_valid and cb.email.is_valid:
        em_cmp = compare_emails(ca.email, cb.email)
        if em_cmp.is_match:
            w_em = 0.48 if not ca.email.is_role_account else 0.24
            ev.append(SignalEvidence("EMAIL", w_em, f"matching email ({ca.email.email})"))
        elif not ca.email.is_free_provider and ca.email.domain == cb.email.domain:
            ev.append(SignalEvidence("CORPORATE_EMAIL_DOMAIN", 0.18, f"shared corporate email domain (@{ca.email.domain})"))
        else:
            ev.append(
                SignalEvidence(
                    "EMAIL",
                    0.06,
                    f"email differs ({ca.email.email} vs {cb.email.email})",
                    is_conflict=True,
                )
            )

    if ca.website and cb.website and ca.website.is_valid and cb.website.is_valid:
        u_cmp = compare_urls(ca.website, cb.website)
        if u_cmp.is_match or ca.website.domain == cb.website.domain:
            ev.append(SignalEvidence("WEBSITE_DOMAIN", 0.32, f"matching website domain ({ca.website.domain})"))

    # 7. Member Roster Overlap (Partnerships / Teams / Shared Branch Advisors)
    if member_roster_a is not None and member_roster_b is not None:
        r_res = score_member_rosters(member_roster_a, member_roster_b, same_firm=same_org)
        if r_res.is_match:
            ev.append(
                SignalEvidence(
                    "MEMBER_ROSTER",
                    min(0.60, 0.45 + 0.15 * r_res.jaccard),
                    f"{r_res.shared_count} shared roster member(s) ({r_res.match_type}, Jaccard {r_res.jaccard:.2f})",
                )
            )
        elif r_res.is_partial_candidate:
            ev.append(
                SignalEvidence(
                    "PARTIAL_MEMBER_ROSTER",
                    0.34,
                    f"{r_res.shared_count} shared roster member(s) ({r_res.size_a} vs {r_res.size_b}, Jaccard {r_res.jaccard:.2f})",
                )
            )
        elif r_res.match_type == "DISJOINT_ROSTERS":
            ev.append(SignalEvidence("MEMBER_ROSTER", 0.10, "member rosters are disjoint", is_conflict=True))

    if frequency_stats is not None and scoring_mode != "static":
        ev = _apply_idf_adjustment(ev, frequency_stats, ca, cb)
    if profile is not None:
        ev = apply_profile_weights(profile, ev)
    if scoring_mode == "fellegi_sunter":
        model = fellegi_sunter_model if fellegi_sunter_model is not None else FellegiSunterModel()
        return model.score_evidence(
            ev,
            match_threshold=match_threshold,
            potential_threshold=potential_threshold,
            hard_id_matched=hard_id,
        )
    return synthesize_scored_match(
        ev,
        match_threshold=match_threshold,
        potential_threshold=potential_threshold,
        hard_id_matched=hard_id,
    )
