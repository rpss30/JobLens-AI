from datetime import UTC, datetime

import pandas as pd
import pytest

from scripts.validate_jobs_snapshot import (
    build_markdown_summary,
    drop_bad_postings,
    find_blocking_problems,
    main,
)


NOW = datetime(2026, 6, 21, 18, tzinfo=UTC)


def build_snapshot(job_count: int = 20) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "job_id": f"job-{index}",
                "title": f"Job {index}",
                "company": f"Company {index}",
                "location": f"Location {index}",
                "description": "Build production software.",
                "source": "source",
                "source_url": f"https://example.com/jobs/{index}",
                "fetched_at": "2026-06-21T12:00:00+00:00",
                "role_category": "Software Engineering",
                "extracted_skills": "['python', 'sql']",
                "skills_text": "python, sql",
                "skill_extraction_provider": "groq",
            }
            for index in range(job_count)
        ]
    )


def test_bad_postings_are_dropped_and_counted_by_reason():
    snapshot = build_snapshot()
    snapshot.loc[0, "title"] = None
    snapshot.loc[1, "source_url"] = "not a link"
    snapshot.loc[2, "job_id"] = "job-3"
    snapshot.loc[4, "source_url"] = snapshot.loc[5, "source_url"]
    snapshot.loc[6, "fetched_at"] = "2026-06-10T12:00:00+00:00"

    kept, dropped = drop_bad_postings(snapshot, now=NOW)

    assert len(kept) == 15
    # The first of two postings sharing an id or link is the one kept.
    assert "job-4" in set(kept["job_id"])
    assert dropped == {
        "missing a required value": 1,
        "link does not start with http": 1,
        "not fetched in the last three days": 1,
        "repeated posting": 2,
    }


def test_variety_and_label_source_are_reported_without_blocking():
    snapshot = build_snapshot()
    snapshot["location"] = "Toronto, ON"
    snapshot["company"] = "Example"
    snapshot["skill_extraction_provider"] = "deterministic_fallback"
    snapshot.loc[0, "skills_text"] = ""

    problems = find_blocking_problems(snapshot, baseline_count=20)
    summary = build_markdown_summary(snapshot, baseline_count=20, dropped={})

    assert problems == []
    assert "Jobs: **20** (previously 20)" in summary
    assert "Companies: **1**" in summary
    assert "Locations: **1**" in summary
    assert "Labelled by Groq: **0.0%**" in summary
    assert "Labelled by the fine-tuned model: **0**" in summary
    assert "Postings without skills: **1**" in summary


def test_losing_more_than_a_third_of_the_jobs_blocks():
    # 65% of 20 is 13.
    assert find_blocking_problems(build_snapshot(13), baseline_count=20) == []

    problems = find_blocking_problems(build_snapshot(12), baseline_count=20)

    assert any("below 65%" in problem for problem in problems)


def test_an_empty_or_unreadable_snapshot_blocks():
    empty = build_snapshot().head(0)
    unreadable = build_snapshot().drop(columns=["role_category"])

    assert find_blocking_problems(empty, baseline_count=None)
    assert any(
        "role_category" in problem
        for problem in find_blocking_problems(unreadable, baseline_count=None)
    )


def test_main_saves_only_the_good_postings(tmp_path):
    candidate_path = tmp_path / "candidate.csv"
    baseline_path = tmp_path / "baseline.csv"
    summary_path = tmp_path / "summary.md"
    snapshot = build_snapshot()
    snapshot.loc[0, "title"] = None
    snapshot.to_csv(candidate_path, index=False)
    build_snapshot().to_csv(baseline_path, index=False)

    main(
        candidate_path=candidate_path,
        baseline_path=baseline_path,
        summary_path=summary_path,
        now=NOW,
    )

    assert len(pd.read_csv(candidate_path)) == 19
    assert "1 missing a required value" in summary_path.read_text()


def test_main_blocks_a_stale_fetch_and_says_why(tmp_path):
    candidate_path = tmp_path / "candidate.csv"
    summary_path = tmp_path / "summary.md"
    snapshot = build_snapshot()
    snapshot["fetched_at"] = "2026-06-10T12:00:00+00:00"
    snapshot.to_csv(candidate_path, index=False)

    with pytest.raises(ValueError, match="no usable postings"):
        main(
            candidate_path=candidate_path,
            summary_path=summary_path,
            now=NOW,
        )

    # Written before raising, so the run's own page names the cause.
    assert "20 not fetched in the last three days" in summary_path.read_text()
    # A refused refresh leaves the file as it was, for whoever investigates.
    assert len(pd.read_csv(candidate_path)) == 20
