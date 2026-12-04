"""Аналитика матрицы времён в pandas: рейтинг мест, группировка по категориям и CSV."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from fairpoint.models import Participant, SelectionMode, Venue

FAIR_SPREAD_PENALTY: float = 0.25


@dataclass(frozen=True, slots=True)
class VenueRanking:
    """Итоговая карточка заведения с метриками времени в пути (в минутах)."""

    venue: Venue
    participant_minutes: list[float]
    max_min: float
    mean_min: float
    std_min: float
    sum_min: float
    score: float


@dataclass(frozen=True, slots=True)
class CategorySummary:
    """Сравнительная статистика по категории заведений из groupby."""

    category: str
    venues_count: int
    best_score: float
    avg_max_min: float
    avg_mean_min: float
    avg_std_min: float


@dataclass(frozen=True, slots=True)
class AnalyticsReport:
    """Результат pandas-анализа: рейтинг мест, сводка по категориям и экспорт CSV."""

    rankings: list[VenueRanking]
    category_summary: list[CategorySummary]
    summary_csv: str


def build_analytics_report(
    participants: list[Participant],
    venues: list[Venue],
    durations_sec: list[list[float]],
    mode: SelectionMode = "fair",
    top_n: int = 10,
) -> AnalyticsReport:
    """Считает max/mean/std/sum в DataFrame, ранжирует места и агрегирует по категориям."""
    if not participants or not venues:
        raise ValueError("participants and venues must not be empty")
    if len(durations_sec) != len(participants) or any(
        len(row) != len(venues) for row in durations_sec
    ):
        raise ValueError("durations_sec shape must match participants x venues")

    matrix_df = pd.DataFrame(durations_sec, dtype=float).T / 60.0
    weights = pd.Series([p.weight for p in participants], dtype=float)
    norm_weights = weights / float(weights.mean())
    weighted_df = matrix_df.mul(norm_weights, axis=1)

    max_min = matrix_df.max(axis=1)
    mean_min = matrix_df.mean(axis=1)
    std_min = matrix_df.std(axis=1, ddof=0).fillna(0.0)
    sum_min = matrix_df.sum(axis=1)

    if mode == "fair":
        score = weighted_df.max(axis=1) + FAIR_SPREAD_PENALTY * weighted_df.std(
            axis=1, ddof=0
        ).fillna(0.0)
    else:
        score = weighted_df.mean(axis=1)

    summary_df = pd.DataFrame(
        {
            "idx": list(range(len(venues))),
            "osm_id": [v.osm_id for v in venues],
            "name": [v.name for v in venues],
            "category": [v.category for v in venues],
            "max_min": max_min.round(2),
            "mean_min": mean_min.round(2),
            "std_min": std_min.round(2),
            "sum_min": sum_min.round(2),
            "score": score.round(2),
        }
    ).sort_values(["score", "max_min", "mean_min"], ascending=True)

    grouped_df = (
        summary_df.groupby("category", as_index=False)
        .agg(
            venues_count=("osm_id", "count"),
            best_score=("score", "min"),
            avg_max_min=("max_min", "mean"),
            avg_mean_min=("mean_min", "mean"),
            avg_std_min=("std_min", "mean"),
        )
        .sort_values("best_score", ascending=True)
    )

    export_cols = [
        "osm_id",
        "name",
        "category",
        "max_min",
        "mean_min",
        "std_min",
        "sum_min",
        "score",
    ]
    summary_csv = summary_df[export_cols].to_csv(index=False)

    rankings: list[VenueRanking] = []
    for idx_val, max_v, mean_v, std_v, sum_v, score_v in zip(
        summary_df["idx"].tolist(),
        summary_df["max_min"].tolist(),
        summary_df["mean_min"].tolist(),
        summary_df["std_min"].tolist(),
        summary_df["sum_min"].tolist(),
        summary_df["score"].tolist(),
    ):
        venue_idx = int(idx_val)
        p_minutes = [
            round(durations_sec[i][venue_idx] / 60.0, 2)
            for i in range(len(participants))
        ]
        rankings.append(
            VenueRanking(
                venue=venues[venue_idx],
                participant_minutes=p_minutes,
                max_min=float(max_v),
                mean_min=float(mean_v),
                std_min=float(std_v),
                sum_min=float(sum_v),
                score=float(score_v),
            )
        )

    category_summary = [
        CategorySummary(
            category=str(cat),
            venues_count=int(cnt),
            best_score=round(float(best), 2),
            avg_max_min=round(float(avg_max), 2),
            avg_mean_min=round(float(avg_mean), 2),
            avg_std_min=round(float(avg_std), 2),
        )
        for cat, cnt, best, avg_max, avg_mean, avg_std in zip(
            grouped_df["category"].tolist(),
            grouped_df["venues_count"].tolist(),
            grouped_df["best_score"].tolist(),
            grouped_df["avg_max_min"].tolist(),
            grouped_df["avg_mean_min"].tolist(),
            grouped_df["avg_std_min"].tolist(),
        )
    ]

    return AnalyticsReport(
        rankings=rankings[:top_n],
        category_summary=category_summary,
        summary_csv=summary_csv,
    )
