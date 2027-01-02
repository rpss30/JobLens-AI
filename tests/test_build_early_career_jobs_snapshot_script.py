from datetime import UTC, datetime

import pandas as pd

from scripts import build_early_career_jobs_snapshot
from src.ingestion.job_page_hydrator import JobPageHydrationResult
from src.skill_extraction.fine_tuned_extractor import FineTunedExtractionError


def raw_job(**overrides):
    row = {
        "job_id": "simplify_new_grad:example:1",
        "title": "Software Engineer New Grad",
        "company": "ExampleCo",
        "location": "Seattle, WA",
        "description": "New-grad index listing for Software Engineering.",
        "experience_level": "Entry Level",
        "source": "simplify_new_grad",
        "source_url": "https://example.com/job",
        "fetched_at": "2026-08-24T12:00:00+00:00",
        "role_category": "Software Engineering",
    }
    row.update(overrides)
    return row


def test_build_processed_row_uses_hydrated_description(monkeypatch) -> None:
    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "hydrate_job_page",
        lambda *args, **kwargs: JobPageHydrationResult(
            description="Build APIs with Python, SQL, Docker, and React.",
            provider="apply_page",
            status_code=200,
        ),
    )

    row = build_early_career_jobs_snapshot.build_processed_row(raw_job())

    assert row["description"] == "Build APIs with Python, SQL, Docker, and React."
    assert row["description_hydration_provider"] == "apply_page"
    assert row["description_hydration_status_code"] == 200
    assert row["extracted_skills"] == ["python", "sql", "docker", "react"]
    assert row["skills_text"] == "python, sql, docker, react"
    assert row["skill_extraction_provider"] == "deterministic_skill_dictionary"


def test_build_processed_row_drops_a_posting_it_cannot_read(monkeypatch) -> None:
    """The index summary is not a job description, so it is not kept as one.

    Keeping it is how 179 of 298 postings in the previous dataset shipped
    holding "New-grad job listing from SimplifyJobs" instead of a
    description, with 59% of the dataset carrying no skills at all.
    """
    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "hydrate_job_page",
        lambda *args, **kwargs: JobPageHydrationResult(
            description="",
            provider="source_index_fallback",
            status_code=200,
            error="application page did not expose enough static job text",
        ),
    )

    unreadable = raw_job(
        description="Role: Software Engineer New Grad. Apply URL: https://example.com/job."
    )

    assert build_early_career_jobs_snapshot.build_processed_row(unreadable) is None

    # The index summary is still available to anyone who asks for it, so a
    # run can be inspected without one being shipped by default.
    kept = build_early_career_jobs_snapshot.build_processed_row(
        unreadable,
        require_hydrated_description=False,
    )

    assert kept is not None
    assert kept["description"].startswith("Role: Software Engineer")
    assert kept["description_hydration_provider"] == "source_index_fallback"
    assert "not expose enough" in kept["description_hydration_error"]


def test_process_early_career_jobs_counts_what_it_dropped(monkeypatch) -> None:
    """A dataset that shrinks has to say so, not quietly get smaller."""
    descriptions = iter(["", "Build services with Python. " * 40])

    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "hydrate_job_page",
        lambda *args, **kwargs: JobPageHydrationResult(
            description=next(descriptions),
            provider="greenhouse_api",
        ),
    )

    rows, dropped = build_early_career_jobs_snapshot.process_early_career_jobs(
        [raw_job(), raw_job()],
    )

    assert len(rows) == 1
    assert dropped == 1


def test_main_writes_processed_dataset_and_summary(monkeypatch, tmp_path) -> None:
    input_path = tmp_path / "simplify.csv"
    output_path = tmp_path / "early_career.csv"
    summary_path = tmp_path / "summary.json"
    markdown_path = tmp_path / "summary.md"

    pd.DataFrame(
        [
            raw_job(),
            raw_job(
                job_id="simplify_new_grad:example:2",
                title="Data Engineer New Grad",
                source_url="https://example.com/data",
                role_category="Data Engineering",
            ),
        ]
    ).to_csv(input_path, index=False)

    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "current_utc_time",
        lambda: datetime(2026, 8, 24, 12, tzinfo=UTC),
    )
    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "hydrate_job_page",
        lambda *args, **kwargs: JobPageHydrationResult(
            description="Build data APIs with Python and SQL.",
            provider="apply_page",
            status_code=200,
        ),
    )

    build_early_career_jobs_snapshot.main(
        input_path=input_path,
        output_path=output_path,
        summary_path=summary_path,
        summary_markdown_path=markdown_path,
    )

    output_df = pd.read_csv(output_path)

    assert output_df["skills_text"].tolist() == ["python, sql", "python, sql"]
    assert '"source_type": "early_career_global_build"' in summary_path.read_text(
        encoding="utf-8"
    )
    assert '"skill_coverage": 1.0' in summary_path.read_text(encoding="utf-8")
    assert "## Early Career Global Build Run" in markdown_path.read_text(
        encoding="utf-8"
    )


def test_main_keeps_groq_labels_only_while_the_description_is_unchanged(
    monkeypatch, tmp_path
) -> None:
    """A weekly rebuild must not throw away labels that were paid for.

    The label belongs to the text it was read from, so a rewritten posting
    goes back to the dictionary until Groq reads it again.
    """
    input_path = tmp_path / "simplify.csv"
    output_path = tmp_path / "early_career.csv"
    pd.DataFrame(
        [
            raw_job(job_id="unchanged", source_url="https://example.com/unchanged"),
            raw_job(job_id="rewritten", source_url="https://example.com/rewritten"),
        ]
    ).to_csv(input_path, index=False)
    descriptions = {
        "https://example.com/unchanged": "Build APIs with Python.",
        "https://example.com/rewritten": "Build APIs with Python.",
    }
    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "hydrate_job_page",
        lambda url, **kwargs: JobPageHydrationResult(
            description=descriptions[url],
            provider="apply_page",
        ),
    )

    def rebuild() -> pd.DataFrame:
        build_early_career_jobs_snapshot.main(
            input_path=input_path,
            output_path=output_path,
        )
        return pd.read_csv(output_path)

    labelled = rebuild()
    labelled["extracted_skills"] = "['python', 'api design']"
    labelled["skills_text"] = "python, api design"
    labelled["skill_extraction_provider"] = "groq"
    labelled["skill_extraction_model"] = "openai/gpt-oss-120b"
    labelled["skill_extraction_prompt_version"] = "skill-extraction-v2"
    labelled["skill_extraction_confidence"] = 0.9
    labelled.to_csv(output_path, index=False)

    descriptions["https://example.com/rewritten"] = "Build pipelines with SQL."
    rebuilt = rebuild().set_index("job_id")

    kept = rebuilt.loc["unchanged"]
    assert kept["extracted_skills"] == "['python', 'api design']"
    assert kept["skills_text"] == "python, api design"
    assert kept["skill_extraction_provider"] == "groq"
    assert kept["skill_extraction_model"] == "openai/gpt-oss-120b"
    assert kept["skill_extraction_prompt_version"] == "skill-extraction-v2"
    assert kept["skill_extraction_confidence"] == 0.9

    replaced = rebuilt.loc["rewritten"]
    assert replaced["skills_text"] == "sql"
    assert replaced["skill_extraction_provider"] == "deterministic_skill_dictionary"


def test_fine_tuned_model_adds_to_the_dictionary_and_is_reused(
    monkeypatch, tmp_path
) -> None:
    """A posting is read once, and a failed read leaves the dictionary's answer."""
    input_path = tmp_path / "simplify.csv"
    output_path = tmp_path / "early_career.csv"
    pd.DataFrame(
        [
            raw_job(job_id="read", title="Backend Engineer"),
            raw_job(job_id="failed", title="Broken Engineer"),
        ]
    ).to_csv(input_path, index=False)
    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "hydrate_job_page",
        lambda *args, **kwargs: JobPageHydrationResult(
            description="Build message brokers with Python.",
            provider="apply_page",
        ),
    )
    titles_read = []

    def read_with_model(title, description, *, server_url):
        titles_read.append(title)

        if title == "Broken Engineer":
            raise FineTunedExtractionError("unreadable answer")

        return ["message brokers", "python"]

    monkeypatch.setattr(
        build_early_career_jobs_snapshot,
        "extract_skills_with_fine_tuned_model",
        read_with_model,
    )

    def rebuild() -> pd.DataFrame:
        build_early_career_jobs_snapshot.main(
            input_path=input_path,
            output_path=output_path,
            fine_tuned_server_url="http://127.0.0.1:8080",
        )
        return pd.read_csv(output_path).set_index("job_id")

    first = rebuild()
    assert first.loc["read", "skills_text"] == "message brokers, python"
    assert first.loc["read", "skill_extraction_provider"] == "fine_tuned"
    assert first.loc["failed", "skills_text"] == "python"
    assert (
        first.loc["failed", "skill_extraction_provider"]
        == "deterministic_skill_dictionary"
    )
    assert "unreadable answer" in first.loc["failed", "skill_extraction_error"]

    second = rebuild()
    assert second.loc["read", "skills_text"] == "message brokers, python"
    assert titles_read == ["Backend Engineer", "Broken Engineer", "Broken Engineer"]
