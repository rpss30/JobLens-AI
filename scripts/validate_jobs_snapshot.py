"""Check refreshed jobs before they replace the ones the app is serving.

Both weekly refreshes run this, and it is the only thing that can turn one
away. A single bad posting is dropped and counted. The refresh is blocked only
when the data as a whole cannot be trusted: nothing usable was fetched, the app
cannot read it, or more than a third of the jobs have gone.

How many cities, companies or Groq labels a week brings is reported, never
blocked on. Those move with the job market, and blocking on them left the site
serving older jobs than it needed to.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime, timedelta
from math import ceil
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from src.analysis.job_services import (
    get_available_locations,
    get_dataset_snapshot_summary,
    prepare_processed_jobs_for_dashboard,
)
from src.matching.match_engine import score_roles


REQUIRED_COLUMNS = {
    "job_id",
    "title",
    "company",
    "location",
    "description",
    "source",
    "source_url",
    "fetched_at",
    "role_category",
    "extracted_skills",
    "skills_text",
    "skill_extraction_provider",
}
REQUIRED_VALUES = ["job_id", "title", "company", "description", "source_url"]
MINIMUM_BASELINE_RATIO = 0.65
MAXIMUM_POSTING_AGE = timedelta(days=3)


def text_column(snapshot_df: pd.DataFrame, column: str) -> pd.Series:
    return snapshot_df[column].fillna("").astype(str).str.strip()


def drop_bad_postings(
    snapshot_df: pd.DataFrame,
    *,
    now: datetime | None = None,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Return the usable postings, and how many were dropped for each reason."""
    fetched_at = pd.to_datetime(
        snapshot_df["fetched_at"], errors="coerce", utc=True, format="mixed"
    )
    oldest_allowed = (now or datetime.now(UTC)) - MAXIMUM_POSTING_AGE
    missing_value = pd.Series(False, index=snapshot_df.index)

    for column in REQUIRED_VALUES:
        missing_value |= text_column(snapshot_df, column).eq("")

    checks = {
        "missing a required value": missing_value,
        "link does not start with http": ~text_column(
            snapshot_df, "source_url"
        ).str.startswith("http"),
        "not fetched in the last three days": ~(fetched_at >= oldest_allowed),
    }
    kept_df = snapshot_df
    dropped: dict[str, int] = {}

    # One at a time, so a posting with two faults is counted once.
    for reason, is_bad in checks.items():
        bad_rows = is_bad.loc[kept_df.index]
        dropped[reason] = int(bad_rows.sum())
        kept_df = kept_df[~bad_rows]

    # Last, so a good copy is not thrown away in favour of a bad one.
    unique_df = kept_df.drop_duplicates("job_id").drop_duplicates("source_url")
    dropped["repeated posting"] = len(kept_df) - len(unique_df)

    return unique_df, {
        reason: count for reason, count in dropped.items() if count
    }


def find_missing_columns(snapshot_df: pd.DataFrame) -> list[str]:
    return sorted(REQUIRED_COLUMNS - set(snapshot_df.columns))


def find_blocking_problems(
    snapshot_df: pd.DataFrame,
    *,
    baseline_count: int | None,
) -> list[str]:
    """Return the reasons, if any, not to publish these postings."""
    missing_columns = find_missing_columns(snapshot_df)

    if missing_columns:
        return [f"Missing required columns: {', '.join(missing_columns)}."]

    if snapshot_df.empty:
        return ["The refresh produced no usable postings."]

    problems = []

    if baseline_count:
        minimum_count = ceil(baseline_count * MINIMUM_BASELINE_RATIO)

        if len(snapshot_df) < minimum_count:
            problems.append(
                f"Job count {len(snapshot_df)} is below 65% of the "
                f"{baseline_count} jobs being served now."
            )

    # Tried rather than inspected: whatever stops the app reading the file is
    # a problem, including causes nobody has thought to list.
    try:
        jobs_df = prepare_processed_jobs_for_dashboard(snapshot_df)
        get_available_locations(jobs_df)
        get_dataset_snapshot_summary(jobs_df)
        score_roles(jobs_df, ["Python", "SQL"])
    except Exception as error:
        problems.append(
            f"The app cannot read it: {type(error).__name__}: {error}"
        )

    return problems


def build_markdown_summary(
    snapshot_df: pd.DataFrame,
    *,
    baseline_count: int | None,
    dropped: dict[str, int],
) -> str:
    """Describe the refreshed jobs for the pull request and the run page."""
    baseline_text = (
        f" (previously {baseline_count})" if baseline_count is not None else ""
    )
    providers = text_column(snapshot_df, "skill_extraction_provider")
    groq_share = providers.eq("groq").mean() if not snapshot_df.empty else 0.0
    # Shown because the refresh carries on without the model when it fails.
    fine_tuned_count = int(providers.eq("fine_tuned").sum())
    without_skills = int(text_column(snapshot_df, "skills_text").eq("").sum())
    role_categories = ", ".join(
        sorted(snapshot_df["role_category"].dropna().unique())
    )
    dropped_text = (
        ", ".join(f"{count} {reason}" for reason, count in dropped.items())
        or "none"
    )

    return "\n".join(
        [
            "## Snapshot Quality",
            "",
            f"- Jobs: **{len(snapshot_df)}**{baseline_text}",
            f"- Bad postings dropped: {dropped_text}",
            f"- Companies: **{snapshot_df['company'].nunique()}**",
            f"- Locations: **{snapshot_df['location'].nunique()}**",
            f"- Source platforms: **{snapshot_df['source'].nunique()}**",
            f"- Labelled by Groq: **{groq_share:.1%}**",
            f"- Labelled by the fine-tuned model: **{fine_tuned_count}**",
            f"- Postings without skills: **{without_skills}**",
            f"- Role categories: {role_categories}",
            "",
        ]
    )


def main(
    *,
    candidate_path: Path,
    baseline_path: Path | None = None,
    summary_path: Path | None = None,
    now: datetime | None = None,
) -> None:
    candidate_df = pd.read_csv(candidate_path)
    baseline_count = (
        len(pd.read_csv(baseline_path))
        if baseline_path is not None and baseline_path.exists()
        else None
    )
    summary = "## Snapshot Quality\n"

    if not find_missing_columns(candidate_df):
        candidate_df, dropped = drop_bad_postings(candidate_df, now=now)
        summary = build_markdown_summary(
            candidate_df,
            baseline_count=baseline_count,
            dropped=dropped,
        )

    problems = find_blocking_problems(
        candidate_df,
        baseline_count=baseline_count,
    )
    formatted_problems = "\n".join(f"- {problem}" for problem in problems)

    if problems:
        summary = f"{summary}\n### Not published\n\n{formatted_problems}\n"

    print(summary)

    # Before raising, so a blocked refresh still says why on its own page.
    if summary_path is not None:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(summary, encoding="utf-8")

    if problems:
        raise ValueError(f"Refresh blocked:\n{formatted_problems}")

    candidate_df.to_csv(candidate_path, index=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Drop bad postings and decide whether a refresh can publish."
    )
    parser.add_argument("--candidate-path", type=Path, required=True)
    parser.add_argument("--baseline-path", type=Path)
    parser.add_argument("--summary-path", type=Path)
    arguments = parser.parse_args()

    main(
        candidate_path=arguments.candidate_path,
        baseline_path=arguments.baseline_path,
        summary_path=arguments.summary_path,
    )
