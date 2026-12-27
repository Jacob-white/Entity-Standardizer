"""Precision/Recall Calibration and Threshold Evaluation Benchmark Harness."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from entity_standardizer.joint import StandardizedContact
from entity_standardizer.scoring import (
    EntityScoringProfile,
    FellegiSunterModel,
    ScoredEntityMatch,
    TermFrequencyStats,
    explain_and_score_entities,
)


@dataclass(slots=True)
class LabeledEntityPair:
    """Labeled ground-truth pair for evaluating precision, recall, F1, and trap resistance."""

    left: StandardizedContact | dict[str, Any]
    right: StandardizedContact | dict[str, Any]
    expected_match: bool
    external_id_left: str | None = None
    external_id_right: str | None = None
    crd_left: str | None = None
    crd_right: str | None = None
    roster_left: Iterable[str] | None = None
    roster_right: Iterable[str] | None = None
    label_reason: str = ""


@dataclass(slots=True)
class CalibrationReport:
    """Summary precision, recall, F1, false-positive rate, and threshold sweep recommendations."""

    total_pairs: int
    positive_pairs: int
    negative_pairs: int
    true_positives: int
    false_positives: int
    true_negatives: int
    false_negatives: int
    potential_flags: int
    precision: float
    recall: float
    f1: float
    false_positive_rate: float
    match_threshold: float
    potential_threshold: float
    recommended_match_threshold: float
    recommended_potential_threshold: float
    recommended_f1: float
    signal_stats: dict[str, dict[str, int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize calibration metrics to a JSON-compatible dictionary."""
        return {
            "total_pairs": self.total_pairs,
            "positive_pairs": self.positive_pairs,
            "negative_pairs": self.negative_pairs,
            "true_positives": self.true_positives,
            "false_positives": self.false_positives,
            "true_negatives": self.true_negatives,
            "false_negatives": self.false_negatives,
            "potential_flags": self.potential_flags,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "false_positive_rate": round(self.false_positive_rate, 4),
            "match_threshold": self.match_threshold,
            "potential_threshold": self.potential_threshold,
            "recommended_match_threshold": self.recommended_match_threshold,
            "recommended_potential_threshold": self.recommended_potential_threshold,
            "recommended_f1": round(self.recommended_f1, 4),
            "signal_stats": {k: dict(v) for k, v in self.signal_stats.items()},
        }


def _compute_prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0.0 else 0.0
    return round(prec, 4), round(rec, 4), round(f1, 4)


def recommend_threshold_adjustments(
    scored_outcomes: Sequence[tuple[float, bool]],
    *,
    candidates: Sequence[float] = (0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85),
) -> tuple[float, float, float]:
    """Sweep candidate match thresholds and return (best_match_threshold, suggested_potential_threshold, best_f1)."""
    if not any(expected for _, expected in scored_outcomes):
        return 0.70, 0.50, 0.0
    best_thr = 0.70
    best_f1 = -1.0
    best_fp = 10**9
    for thr in candidates:
        tp = sum(1 for sc, exp in scored_outcomes if sc >= thr and exp)
        fp = sum(1 for sc, exp in scored_outcomes if sc >= thr and not exp)
        fn = sum(1 for sc, exp in scored_outcomes if sc < thr and exp)
        _, _, f1 = _compute_prf(tp, fp, fn)
        cand_key = (f1, -fp)
        best_key = (best_f1, -best_fp)
        if cand_key > best_key:
            best_f1 = f1
            best_fp = fp
            best_thr = round(float(thr), 2)
    pot_thr = round(max(0.40, best_thr - 0.20), 2)
    return best_thr, pot_thr, round(max(0.0, best_f1), 4)


def evaluate_scoring_calibration(
    pairs: Sequence[LabeledEntityPair],
    *,
    match_threshold: float | None = None,
    potential_threshold: float | None = None,
    switchboard_phones: Iterable[str] | None = None,
    profile: str | EntityScoringProfile | None = None,
    frequency_stats: TermFrequencyStats | None = None,
    scoring_mode: str = "hybrid_idf",
    fellegi_sunter_model: FellegiSunterModel | None = None,
) -> CalibrationReport:
    """Evaluate precision, recall, F1, false-positive rate, and signal attribution over labeled pairs."""
    from entity_standardizer.scoring import _resolve_thresholds

    eff_m_thr, eff_p_thr = _resolve_thresholds(profile, match_threshold, potential_threshold)
    tp = fp = tn = fn = pot_flags = 0
    pos_total = neg_total = 0
    signal_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0})
    raw_outcomes: list[tuple[float, bool]] = []

    for pair in pairs:
        res: ScoredEntityMatch = explain_and_score_entities(
            pair.left,
            pair.right,
            external_id_a=pair.external_id_left,
            external_id_b=pair.external_id_right,
            crd_a=pair.crd_left,
            crd_b=pair.crd_right,
            member_roster_a=pair.roster_left,
            member_roster_b=pair.roster_right,
            switchboard_phones=switchboard_phones,
            match_threshold=eff_m_thr,
            potential_threshold=eff_p_thr,
            profile=profile,
            frequency_stats=frequency_stats,
            scoring_mode=scoring_mode,
            fellegi_sunter_model=fellegi_sunter_model,
        )
        raw_outcomes.append((res.score, pair.expected_match))
        if pair.expected_match:
            pos_total += 1
        else:
            neg_total += 1

        if res.is_match:
            if pair.expected_match:
                tp += 1
                for sig in res.matched_signals:
                    signal_stats[sig]["tp"] += 1
            else:
                fp += 1
                for sig in res.matched_signals:
                    signal_stats[sig]["fp"] += 1
        else:
            if pair.expected_match:
                fn += 1
            else:
                tn += 1
            if res.is_potential_match:
                pot_flags += 1

    prec, rec, f1 = _compute_prf(tp, fp, fn)
    fpr = round(fp / neg_total, 4) if neg_total > 0 else 0.0
    rec_thr, rec_pot, rec_f1 = recommend_threshold_adjustments(raw_outcomes)

    return CalibrationReport(
        total_pairs=len(pairs),
        positive_pairs=pos_total,
        negative_pairs=neg_total,
        true_positives=tp,
        false_positives=fp,
        true_negatives=tn,
        false_negatives=fn,
        potential_flags=pot_flags,
        precision=prec,
        recall=rec,
        f1=f1,
        false_positive_rate=fpr,
        match_threshold=eff_m_thr,
        potential_threshold=eff_p_thr,
        recommended_match_threshold=rec_thr,
        recommended_potential_threshold=rec_pot,
        recommended_f1=rec_f1,
        signal_stats=dict(signal_stats),
    )


@dataclass(slots=True)
class ClusteringQualityReport:
    """B-Cubed and pairwise precision, recall, F1, and over/under-merge counts for entity clustering."""

    total_records: int
    predicted_cluster_count: int
    gold_cluster_count: int
    bcubed_precision: float
    bcubed_recall: float
    bcubed_f1: float
    pairwise_precision: float
    pairwise_recall: float
    pairwise_f1: float
    over_merged_clusters: int
    under_merged_entities: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize clustering quality report to a JSON-compatible dictionary."""
        return {
            "total_records": self.total_records,
            "predicted_cluster_count": self.predicted_cluster_count,
            "gold_cluster_count": self.gold_cluster_count,
            "bcubed_precision": self.bcubed_precision,
            "bcubed_recall": self.bcubed_recall,
            "bcubed_f1": self.bcubed_f1,
            "pairwise_precision": self.pairwise_precision,
            "pairwise_recall": self.pairwise_recall,
            "pairwise_f1": self.pairwise_f1,
            "over_merged_clusters": self.over_merged_clusters,
            "under_merged_entities": self.under_merged_entities,
        }


def _dedupe_cluster_sets(
    clusters: Sequence[Iterable[str]],
    *,
    restrict_to: set[str] | None = None,
) -> list[set[str]]:
    seen: set[str] = set()
    result: list[set[str]] = []
    for cluster in clusters:
        members = {str(x) for x in cluster if x is not None and str(x) != ""}
        if restrict_to is not None:
            members &= restrict_to
        members -= seen
        if members:
            seen |= members
            result.append(members)
    return result


def evaluate_clustering_quality(
    predicted_clusters: Sequence[Iterable[str]],
    gold_clusters: Sequence[Iterable[str]],
) -> ClusteringQualityReport:
    """Compute B-Cubed & pairwise P/R/F1 plus over-merge/under-merge counts against gold entity clusters."""
    gold_sets = _dedupe_cluster_sets(gold_clusters)
    if not gold_sets:
        pred_count = len(_dedupe_cluster_sets(predicted_clusters))
        return ClusteringQualityReport(0, pred_count, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0)

    gold_map: dict[str, int] = {}
    for gid, members in enumerate(gold_sets):
        for m in members:
            gold_map[m] = gid

    all_ids = set(gold_map)
    pred_sets = _dedupe_cluster_sets(predicted_clusters, restrict_to=all_ids)
    pred_map: dict[str, int] = {}
    for pid, members in enumerate(pred_sets):
        for m in members:
            pred_map[m] = pid
    for m in sorted(all_ids - set(pred_map)):
        pid = len(pred_sets)
        pred_sets.append({m})
        pred_map[m] = pid

    n = len(all_ids)
    bc_p = sum(len(pred_sets[pred_map[m]] & gold_sets[gold_map[m]]) / len(pred_sets[pred_map[m]]) for m in all_ids) / n
    bc_r = sum(len(pred_sets[pred_map[m]] & gold_sets[gold_map[m]]) / len(gold_sets[gold_map[m]]) for m in all_ids) / n
    bc_f1 = 2.0 * bc_p * bc_r / (bc_p + bc_r)

    pred_pairs = {(a, b) for s in pred_sets if len(s) > 1 for a, b in combinations(sorted(s), 2)}
    gold_pairs = {(a, b) for s in gold_sets if len(s) > 1 for a, b in combinations(sorted(s), 2)}
    if not pred_pairs and not gold_pairs:
        pw_p = pw_r = pw_f1 = 1.0
    else:
        tp = len(pred_pairs & gold_pairs)
        fp = len(pred_pairs - gold_pairs)
        fn = len(gold_pairs - pred_pairs)
        pw_p, pw_r, pw_f1 = _compute_prf(tp, fp, fn)

    over_merged = sum(1 for ps in pred_sets if len({gold_map[m] for m in ps}) > 1)
    under_merged = sum(1 for gs in gold_sets if len({pred_map[m] for m in gs}) > 1)
    return ClusteringQualityReport(
        total_records=n,
        predicted_cluster_count=len(pred_sets),
        gold_cluster_count=len(gold_sets),
        bcubed_precision=round(bc_p, 4),
        bcubed_recall=round(bc_r, 4),
        bcubed_f1=round(bc_f1, 4),
        pairwise_precision=pw_p,
        pairwise_recall=pw_r,
        pairwise_f1=pw_f1,
        over_merged_clusters=over_merged,
        under_merged_entities=under_merged,
    )
