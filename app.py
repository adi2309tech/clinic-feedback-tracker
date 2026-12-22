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

st.set_page_config(page_title="Clinic Feedback Tracker", layout="wide")
st.title("Doctor / Clinic Appointment & Feedback Tracker")
st.caption("Pandas data cleaning, orphan-join quarantine, scorecards, pivots, and exports.")

DATA_DIR = Path("data")

with st.sidebar:
    st.header("Data Source (Optional Override)")
    doctors_upload = st.file_uploader("Upload doctors.csv", type="csv")
    visits_upload = st.file_uploader("Upload visits.csv", type="csv")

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

with st.sidebar:
    st.header("Filters")
    clinics = sorted(matched["clinic"].dropna().unique().tolist())
    specialties = sorted(matched["specialty"].dropna().unique().tolist())
    tiers = ["Top Performer", "Needs Review", "Probation"]

    selected_clinics = st.multiselect("Clinic", clinics, default=clinics)
    selected_specialties = st.multiselect("Specialty", specialties, default=specialties)
    min_rating = st.slider("Minimum Visit Rating", 1.0, 5.0, 1.0, 0.5)

filtered = matched[
    matched["clinic"].isin(selected_clinics)
    & matched["specialty"].isin(selected_specialties)
    & (matched["rating"].fillna(0) >= min_rating)
].copy()

scorecard = build_scorecard(filtered)
selected_tiers = st.sidebar.multiselect("Tier", tiers, default=tiers)
scorecard = scorecard[scorecard["tier"].isin(selected_tiers)].copy()

pivot = build_pivot(filtered)

# KPI row
c1, c2, c3, c4 = st.columns(4)
c1.metric("Matched Visits", len(filtered))
c2.metric("Quarantined Orphans", len(quarantine))
c3.metric(
    "Avg Rating",
    f"{filtered['rating'].mean():.2f}" if not filtered.empty and filtered["rating"].notna().any() else "N/A",
)
c4.metric(
    "Avg Wait (mins)",
    f"{filtered['valid_wait_mins'].mean():.1f}"
    if not filtered.empty and filtered["valid_wait_mins"].notna().any()
    else "N/A",
)

tab1, tab2, tab3, tab4 = st.tabs(["Scorecard", "Pivot Table", "Quarantine Audit", "Export"])

with tab1:
    st.dataframe(scorecard, use_container_width=True, hide_index=True)

with tab2:
    if pivot.empty:
        st.info("No rows match the current filters.")
    else:
        st.dataframe(pivot, use_container_width=True)

with tab3:
    st.write("Visits whose `doctor_id` did not match `doctors.csv`:")
    st.dataframe(quarantine, use_container_width=True, hide_index=True)

with tab4:
    st.download_button(
        "Download Scorecard CSV",
        data=scorecard.to_csv(index=False).encode("utf-8"),
        file_name="doctor_scorecard.csv",
        mime="text/csv",
    )
    st.download_button(
        "Download Multi-Sheet Excel Report",
        data=to_excel_bytes(scorecard, pivot, filtered, quarantine),
        file_name="clinic_feedback_report.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )