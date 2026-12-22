from pathlib import Path
import pandas as pd
import streamlit as st

from pipeline import (
    build_pivot,
    build_scorecard,
    clean_doctors,
    clean_visits,
    join_and_quarantine,
    to_excel_bytes,
)

st.set_page_config(
    page_title="Clinic Feedback Tracker",
    page_icon="🏥",
    layout="wide",
)

# Subtle professional styling for KPI cards and spacing
st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.8rem;
        padding-bottom: 2rem;
    }
    div[data-testid="stMetric"] {
        background-color: rgba(128, 128, 128, 0.08);
        border: 1px solid rgba(128, 128, 128, 0.18);
        border-radius: 10px;
        padding: 14px 16px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("🏥 Clinic Appointment & Feedback Tracker")
st.caption(
    "Automated data cleaning, orphan-record auditing, doctor scorecards, and interactive analytics."
)

DATA_DIR = Path("data")

with st.sidebar:
    st.header("📂 Data Source")
    st.caption("Leave empty to use the built-in sample clinic datasets.")
    doctors_upload = st.file_uploader("Upload doctors.csv", type="csv")
    visits_upload = st.file_uploader("Upload visits.csv", type="csv")
    st.divider()

doctors_raw = (
    pd.read_csv(doctors_upload)
    if doctors_upload is not None
    else pd.read_csv(DATA_DIR / "doctors.csv")
)
visits_raw = (
    pd.read_csv(visits_upload)
    if visits_upload is not None
    else pd.read_csv(DATA_DIR / "visits.csv")
)

doctors_clean = clean_doctors(doctors_raw)
visits_clean = clean_visits(visits_raw)
matched, quarantine = join_and_quarantine(visits_clean, doctors_clean)

# Cleaning audit stats
duplicates_removed = len(visits_raw) - len(visits_clean)
bad_wait_count = int(visits_clean["bad_wait_flag"].sum())
missing_rating_count = int(visits_clean["missing_rating_flag"].sum())
orphan_count = len(quarantine)

with st.sidebar:
    st.header("🎛️ Filters")
    clinics = sorted(matched["clinic"].dropna().unique().tolist())
    specialties = sorted(matched["specialty"].dropna().unique().tolist())
    tiers = ["Top Performer", "Needs Review", "Probation"]

    selected_clinics = st.multiselect("Clinic", clinics, default=clinics)
    selected_specialties = st.multiselect("Specialty", specialties, default=specialties)
    min_rating = st.slider("Minimum Visit Rating", 1.0, 5.0, 1.0, 0.5)
    selected_tiers = st.multiselect("Performance Tier", tiers, default=tiers)

filtered = matched[
    matched["clinic"].isin(selected_clinics)
    & matched["specialty"].isin(selected_specialties)
    & (matched["rating"].fillna(0) >= min_rating)
].copy()

scorecard_all = build_scorecard(filtered)
scorecard = scorecard_all[scorecard_all["tier"].isin(selected_tiers)].copy()
pivot = build_pivot(filtered)

# --- Top KPI Row ---
c1, c2, c3, c4 = st.columns(4)
c1.metric("Matched Visits", len(filtered))
c2.metric("Active Doctors", filtered["doctor_id"].nunique() if not filtered.empty else 0)
c3.metric(
    "Avg Rating",
    f"{filtered['rating'].mean():.2f} / 5"
    if not filtered.empty and filtered["rating"].notna().any()
    else "N/A",
)
c4.metric(
    "Avg Wait Time",
    f"{filtered['valid_wait_mins'].mean():.1f} mins"
    if not filtered.empty and filtered["valid_wait_mins"].notna().any()
    else "N/A",
)

# --- Quick Insights Banner ---
if not scorecard_all.empty and filtered["valid_wait_mins"].notna().any():
    top_doc = scorecard_all.iloc[0]
    clinic_waits = (
        filtered.dropna(subset=["valid_wait_mins"])
        .groupby("clinic")["valid_wait_mins"]
        .mean()
        .sort_values(ascending=False)
    )
    slowest_clinic = clinic_waits.index[0]
    slowest_wait = clinic_waits.iloc[0]

    st.info(
        f"**Quick Insights:** Top-ranked doctor is **{top_doc['name']}** ({top_doc['specialty']}) "
        f"with an avg rating of **{top_doc['avg_rating']:.2f}** and **{top_doc['avg_wait_mins']:.1f} mins** wait. "
        f"Longest average wait is at **{slowest_clinic} Clinic** (**{slowest_wait:.1f} mins**)."
    )

# --- Data Cleaning Summary ---
with st.expander("🧹 Data Cleaning & Quality Summary", expanded=False):
    q1, q2, q3, q4 = st.columns(4)
    q1.metric("Duplicates Removed", duplicates_removed)
    q2.metric("Invalid Waits Flagged", bad_wait_count)
    q3.metric("Missing Ratings", missing_rating_count)
    q4.metric("Orphan Visits Quarantined", orphan_count)

# --- Main Tabs ---
tab_overview, tab_scorecard, tab_pivot, tab_audit, tab_export = st.tabs(
    ["📊 Overview", "🏆 Scorecard", "🔢 Pivot Table", "🚨 Quarantine Audit", "⬇️ Export"]
)

with tab_overview:
    if filtered.empty:
        st.warning("No visits match your current filters. Adjust the sidebar to view charts.")
    else:
        col_left, col_right = st.columns(2)

        with col_left:
            st.subheader("Average Rating by Doctor")
            doc_ratings = (
                filtered.dropna(subset=["rating"])
                .groupby("name")["rating"]
                .mean()
                .sort_values(ascending=False)
                .round(2)
            )
            st.bar_chart(doc_ratings, color="#2E86AB")

        with col_right:
            st.subheader("Average Wait Time by Clinic (mins)")
            clinic_wait_chart = (
                filtered.dropna(subset=["valid_wait_mins"])
                .groupby("clinic")["valid_wait_mins"]
                .mean()
                .sort_values(ascending=False)
                .round(1)
            )
            st.bar_chart(clinic_wait_chart, color="#F18F01")

        st.subheader("Feedback Tag Breakdown")
        tag_counts = filtered["feedback_tag"].value_counts()
        st.bar_chart(tag_counts, color="#4CAF50")

with tab_scorecard:
    st.subheader("Doctor Performance Scorecard")
    st.dataframe(scorecard, use_container_width=True, hide_index=True)

with tab_pivot:
    st.subheader("Average Rating: Specialty × Wait-Time Bucket")
    if pivot.empty:
        st.info("No rows match the current filters.")
    else:
        st.dataframe(pivot, use_container_width=True)

with tab_audit:
    st.subheader("Quarantined Visits (Orphan Records)")
    st.write("These visits reference a `doctor_id` that does not exist in `doctors.csv`:")
    st.dataframe(quarantine, use_container_width=True, hide_index=True)

with tab_export:
    st.subheader("Download Reports")
    st.write("Export the currently filtered results for offline sharing or presentations.")
    e1, e2 = st.columns(2)
    with e1:
        st.download_button(
            "📄 Download Scorecard (CSV)",
            data=scorecard.to_csv(index=False).encode("utf-8"),
            file_name="doctor_scorecard.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with e2:
        st.download_button(
            "📘 Download Full Excel Report (.xlsx)",
            data=to_excel_bytes(scorecard, pivot, filtered, quarantine),
            file_name="clinic_feedback_report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )