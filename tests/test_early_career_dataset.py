from pathlib import Path

from src.analysis.job_services import (
    EARLY_CAREER_GLOBAL_PATH,
    load_processed_jobs_from_csv,
)


INDEX_SUMMARY_PREFIX = "New-grad job listing from SimplifyJobs"


def test_early_career_global_dataset_is_packaged_for_app() -> None:
    """
    The dataset is rebuilt weekly from a public index that turns over fast,
    so every figure here is a floor rather than a fixed size. An earlier
    version of this case pinned the exact count and required that at least
    100 postings had failed hydration, which made a dataset that was 60%
    placeholder text the condition for passing.
    """
    dataset_path = Path(EARLY_CAREER_GLOBAL_PATH)

    assert dataset_path.exists()

    jobs_df = load_processed_jobs_from_csv(str(dataset_path))

    assert len(jobs_df) >= 150
    assert jobs_df["source"].eq("simplify_new_grad").all()
    assert jobs_df["experience_level"].eq("Entry Level").all()
    assert jobs_df["job_id"].is_unique
    assert jobs_df["source_url"].is_unique
    assert jobs_df["company"].nunique() >= 100
    assert jobs_df["location"].nunique() >= 60

    role_categories = set(jobs_df["role_category"].dropna().tolist())
    # Which specialisms are hiring moves week to week; that software roles
    # dominate a new-grad index does not.
    assert "Software Engineering" in role_categories
    assert len(role_categories) >= 3

    descriptions = jobs_df["description"].fillna("").astype(str)

    # Every posting carries a description read from its board, not the one
    # line of summary the index publishes about it.
    assert not descriptions.str.startswith(INDEX_SUMMARY_PREFIX).any()
    assert descriptions.str.len().min() >= 500

    skill_coverage = (
        jobs_df["skills_text"]
        .fillna("")
        .astype(str)
        .str.strip()
        .ne("")
        .mean()
    )

    # Measured at 0.90 with the dictionary extractor over descriptions that
    # are real. The previous floor of 0.35 described a dataset where most
    # postings had nothing to read.
    assert skill_coverage >= 0.80
