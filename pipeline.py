from __future__ import annotations

from io import BytesIO
import numpy as np
import pandas as pd


def clean_doctors(df: pd.DataFrame, reference_date: pd.Timestamp | None = None) -> pd.DataFrame:
    """Clean doctor profiles and compute tenure buckets."""
    out = df.copy()

    for col in ["doctor_id", "name", "specialty", "clinic"]:
        if col in out.columns:
            out[col] = out[col].astype("string").str.strip()

    out["specialty"] = out["specialty"].str.title()
    out["clinic"] = out["clinic"].str.title()

    out["joining_date"] = pd.to_datetime(out["joining_date"], errors="coerce")

    ref = pd.Timestamp.today().normalize() if reference_date is None else pd.Timestamp(reference_date)
    tenure_days = (ref - out["joining_date"]).dt.days
    out["tenure_months"] = (tenure_days / 30.4375).round(1)

    out["tenure_bucket"] = pd.cut(
        out["tenure_months"],
        bins=[-np.inf, 6, 12, 24, 60, np.inf],
        labels=["0-6m", "6-12m", "1-2y", "2-5y", "5y+"],
    )
    out["tenure_bucket"] = out["tenure_bucket"].astype("string").fillna("Unknown")

    return out


def clean_visits(df: pd.DataFrame) -> pd.DataFrame:
    """Deduplicate visits, coerce types, and attach data-quality flags."""
    out = df.copy()

    out = out.drop_duplicates(subset=["visit_id"], keep="first").reset_index(drop=True)

    for col in ["visit_id", "doctor_id", "feedback_tag"]:
        if col in out.columns:
            out[col] = out[col].astype("string").str.strip()

    out["feedback_tag"] = out["feedback_tag"].replace("", pd.NA).fillna("Unspecified")
    out["visit_date"] = pd.to_datetime(out["visit_date"], errors="coerce")

    out["wait_mins"] = pd.to_numeric(out["wait_mins"], errors="coerce")
    out["rating"] = pd.to_numeric(out["rating"], errors="coerce")

    out["bad_wait_flag"] = (
        out["wait_mins"].isna() | (out["wait_mins"] < 0) | (out["wait_mins"] > 120)
    )
    out["missing_rating_flag"] = out["rating"].isna()
    out["valid_wait_mins"] = out["wait_mins"].where(~out["bad_wait_flag"])

    out["wait_bucket"] = pd.cut(
        out["valid_wait_mins"],
        bins=[-np.inf, 15, 30, 60, np.inf],
        labels=["<=15m", "16-30m", "31-60m", "60m+"],
    )
    out["wait_bucket"] = out["wait_bucket"].astype("string").fillna("Flagged/Unknown")

    return out


def join_and_quarantine(
    visits_clean: pd.DataFrame, doctors_clean: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Left-join visits to doctors with indicator; separate orphan records."""
    merged = pd.merge(
        visits_clean,
        doctors_clean,
        on="doctor_id",
        how="left",
        indicator=True,
    )

    matched = merged[merged["_merge"] == "both"].drop(columns=["_merge"]).copy()
    quarantine = merged[merged["_merge"] != "both"].drop(columns=["_merge"]).copy()
    return matched, quarantine


def build_scorecard(matched: pd.DataFrame) -> pd.DataFrame:
    """Aggregate metrics per doctor, rank them, and assign performance tiers."""
    if matched.empty:
        return pd.DataFrame(
            columns=[
                "doctor_id",
                "name",
                "specialty",
                "clinic",
                "tenure_bucket",
                "visits_count",
                "avg_rating",
                "avg_wait_mins",
                "flagged_visits",
                "score",
                "rank",
                "tier",
            ]
        )

    scorecard = (
        matched.groupby(
            ["doctor_id", "name", "specialty", "clinic", "tenure_bucket"],
            dropna=False,
            as_index=False,
        )
        .agg(
            visits_count=("visit_id", "count"),
            avg_rating=("rating", "mean"),
            avg_wait_mins=("valid_wait_mins", "mean"),
            flagged_visits=("bad_wait_flag", "sum"),
        )
    )

    scorecard["avg_rating"] = scorecard["avg_rating"].round(2)
    scorecard["avg_wait_mins"] = scorecard["avg_wait_mins"].round(1)

    # Composite score: higher rating + lower wait time (fallback 25m if all waits flagged)
    wait_for_score = scorecard["avg_wait_mins"].fillna(25.0)
    rating_for_score = scorecard["avg_rating"].fillna(0.0)
    scorecard["score"] = (rating_for_score * 20.0 - wait_for_score * 0.5).round(2)

    scorecard["rank"] = (
        scorecard["score"].rank(method="dense", ascending=False).astype("Int64")
    )

    conditions = [
        (scorecard["avg_rating"] >= 4.3) & (scorecard["avg_wait_mins"] <= 25),
        (scorecard["avg_rating"] >= 3.5) & (scorecard["flagged_visits"] <= 1),
    ]
    choices = ["Top Performer", "Needs Review"]
    scorecard["tier"] = np.select(conditions, choices, default="Probation")

    return scorecard.sort_values(["rank", "name"]).reset_index(drop=True)


def build_pivot(matched: pd.DataFrame) -> pd.DataFrame:
    """Pivot table of average rating by specialty and wait-time bucket."""
    if matched.empty:
        return pd.DataFrame()

    pivot = pd.pivot_table(
        matched,
        values="rating",
        index="specialty",
        columns="wait_bucket",
        aggfunc="mean",
        fill_value=np.nan,
    )
    return pivot.round(2)


def to_excel_bytes(
    scorecard: pd.DataFrame,
    pivot: pd.DataFrame,
    matched: pd.DataFrame,
    quarantine: pd.DataFrame,
) -> bytes:
    """Export multi-sheet Excel report to an in-memory byte buffer."""
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        scorecard.to_excel(writer, sheet_name="Scorecard", index=False)
        pivot.to_excel(writer, sheet_name="Specialty_Wait_Pivot")
        matched.to_excel(writer, sheet_name="Matched_Visits", index=False)
        quarantine.to_excel(writer, sheet_name="Quarantine", index=False)
    buffer.seek(0)
    return buffer.getvalue()


if __name__ == "__main__":
    doctors_raw = pd.read_csv("data/doctors.csv")
    visits_raw = pd.read_csv("data/visits.csv")

    doctors_clean = clean_doctors(doctors_raw)
    visits_clean = clean_visits(visits_raw)
    matched, quarantine = join_and_quarantine(visits_clean, doctors_clean)
    scorecard = build_scorecard(matched)
    pivot = build_pivot(matched)

    print("Doctors:", doctors_raw.shape, "->", doctors_clean.shape)
    print("Visits:", visits_raw.shape, "->", visits_clean.shape)
    print("Matched:", len(matched), "| Quarantined:", len(quarantine))
    print("\n--- Scorecard ---")
    print(scorecard.to_string(index=False))
    print("\n--- Specialty x Wait Bucket Pivot (Avg Rating) ---")
    print(pivot.to_string())