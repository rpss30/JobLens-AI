"""Build the packaged global early-career jobs dataset."""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from scripts.build_canada_jobs_snapshot import load_existing_extractions
from src.ingestion.job_page_hydrator import hydrate_job_page
from src.ingestion.pipeline_runs import (
    build_markdown_run_summary,
    build_single_stage_run_summary,
    current_utc_time,
    validate_job_records,
    write_markdown_run_summary,
    write_run_summary,
)
from src.processing.job_processor import categorize_role, extract_skills, normalize_text
from src.skill_extraction.fine_tuned_extractor import (
    FINE_TUNED_MODEL,
    FineTunedExtractionError,
    extract_skills_with_fine_tuned_model,
)
from src.skill_extraction.fine_tuned_prompt import FINE_TUNED_PROMPT_VERSION
from src.skill_extraction.normalizer import normalize_skill_list


DEFAULT_INPUT_PATH = ROOT_DIR / "data" / "raw" / "simplify_new_grad_jobs.csv"
DEFAULT_OUTPUT_PATH = (
    ROOT_DIR / "data" / "processed" / "early_career_global_jobs.csv"
)
SKILL_EXTRACTION_PROVIDER = "deterministic_skill_dictionary"
SKILL_EXTRACTION_MODEL = "deterministic-skill-dictionary"
SKILL_EXTRACTION_PROMPT_VERSION = "deterministic-skill-dictionary-v1"
GROQ_PROVIDER = "groq"
FINE_TUNED_PROVIDER = "fine_tuned"
MAX_COMBINED_SKILLS = 50
LABEL_COLUMNS = (
    "extracted_skills",
    "skills_text",
    "skill_extraction_provider",
    "skill_extraction_error",
    "skill_extraction_model",
    "skill_extraction_prompt_version",
    "skill_extraction_confidence",
)


def metadata_text(value: object, *, default: str = "") -> str:
    if value is None:
        return default

    try:
        if pd.isna(value):
            return default
    except (TypeError, ValueError):
        pass

    text = str(value).strip()
    return text if text else default


def reusable_label(
    existing_row: dict[str, object] | None,
    clean_description: str,
) -> dict[str, object]:
    """Return the previous label if a model read it from this same text.

    Groq labels cost quota and the fine-tuned model's cost time, so both are
    carried over. Dictionary labels are free to recompute, and recomputing them
    picks up any change to the dictionary.
    """
    if existing_row is None:
        return {}

    provider = metadata_text(existing_row.get("skill_extraction_provider"))
    model = metadata_text(existing_row.get("skill_extraction_model"))

    if provider != GROQ_PROVIDER and (provider, model) != (
        FINE_TUNED_PROVIDER,
        FINE_TUNED_MODEL,
    ):
        return {}

    if metadata_text(existing_row.get("clean_description")) != clean_description:
        return {}

    return {column: existing_row.get(column, "") for column in LABEL_COLUMNS}


def fine_tuned_label(
    title: str,
    description: str,
    *,
    dictionary_skills: list[str],
    server_url: str,
) -> dict[str, object]:
    """Return the model's skills joined with the dictionary's.

    Each finds skills the other misses. If the model fails, only the error is
    returned, which leaves the dictionary's label in place.
    """
    try:
        model_skills = extract_skills_with_fine_tuned_model(
            title, description, server_url=server_url
        )
    except FineTunedExtractionError as error:
        print(f"    fine-tuned model failed, kept the dictionary: {error}")
        return {"skill_extraction_error": str(error)}

    skills = normalize_skill_list(
        [*model_skills, *dictionary_skills], max_skills=MAX_COMBINED_SKILLS
    )

    return {
        "extracted_skills": skills,
        "skills_text": ", ".join(skills),
        "skill_extraction_provider": FINE_TUNED_PROVIDER,
        "skill_extraction_model": FINE_TUNED_MODEL,
        "skill_extraction_prompt_version": FINE_TUNED_PROMPT_VERSION,
        # Unlike Groq, this model was never taught to say how sure it is.
        "skill_extraction_confidence": None,
    }


def build_processed_row(
    job: dict[str, object],
    *,
    existing_row: dict[str, object] | None = None,
    hydrate_descriptions: bool = True,
    min_hydrated_chars: int = 500,
    timeout_seconds: int = 5,
    require_hydrated_description: bool = True,
    fine_tuned_server_url: str | None = None,
) -> dict[str, object] | None:
    """Return a processed early-career job row, or None to drop the posting.

    The index this reads carries a one-line summary, not a job description.
    When hydration cannot reach the posting the row used to keep that summary
    and ship anyway, which is how 179 of 298 postings in the previous dataset
    came to hold a placeholder reading "New-grad job listing from
    SimplifyJobs" where a description belonged. 59% of them yielded no skills
    at all, because there was nothing in them to read.
    """
    title = metadata_text(job.get("title"))
    source_description = metadata_text(job.get("description"))
    source_url = metadata_text(job.get("source_url"))
    hydration_provider = "source_index"
    hydration_status_code: int | str = ""
    hydration_error = ""
    description = source_description

    if hydrate_descriptions:
        hydration_result = hydrate_job_page(
            source_url,
            min_text_chars=min_hydrated_chars,
            timeout_seconds=timeout_seconds,
        )
        hydration_provider = hydration_result.provider
        hydration_status_code = hydration_result.status_code or ""
        hydration_error = hydration_result.error

        if hydration_result.description:
            description = hydration_result.description
        elif require_hydrated_description:
            return None

    clean_title = normalize_text(title)
    clean_description = normalize_text(description)
    skills = extract_skills(description)
    better_label = reusable_label(existing_row, clean_description)

    if not better_label and fine_tuned_server_url:
        better_label = fine_tuned_label(
            title,
            description,
            dictionary_skills=skills,
            server_url=fine_tuned_server_url,
        )

    return {
        **job,
        "description": description,
        "description_formatted": description,
        "clean_title": clean_title,
        "clean_description": clean_description,
        "extracted_skills": skills,
        "skills_text": ", ".join(skills),
        "role_category": categorize_role(title, description),
        "skill_extraction_provider": SKILL_EXTRACTION_PROVIDER,
        "skill_extraction_error": "",
        "skill_extraction_model": SKILL_EXTRACTION_MODEL,
        "skill_extraction_prompt_version": SKILL_EXTRACTION_PROMPT_VERSION,
        "skill_extraction_confidence": 0.5 if skills else 0.0,
        "description_hydration_provider": hydration_provider,
        "description_hydration_status_code": hydration_status_code,
        "description_hydration_error": hydration_error,
        # Last, so a label worth keeping replaces the dictionary's above.
        **better_label,
    }


def process_early_career_jobs(
    jobs: list[dict[str, object]],
    *,
    existing_rows: dict[str, dict[str, object]] | None = None,
    hydrate_descriptions: bool = True,
    min_hydrated_chars: int = 500,
    timeout_seconds: int = 5,
    delay_seconds: float = 0.0,
    checkpoint_path: Path | None = None,
    require_hydrated_description: bool = True,
    fine_tuned_server_url: str | None = None,
) -> tuple[list[dict[str, object]], int]:
    """Process postings, returning the rows kept and how many were dropped."""
    existing_rows = existing_rows or {}
    processed_rows: list[dict[str, object]] = []
    dropped_count = 0

    for index, job in enumerate(jobs, start=1):
        print(f"[{index}/{len(jobs)}] Processing {job.get('title')}")
        row = build_processed_row(
            job,
            existing_row=existing_rows.get(str(job.get("job_id"))),
            hydrate_descriptions=hydrate_descriptions,
            min_hydrated_chars=min_hydrated_chars,
            timeout_seconds=timeout_seconds,
            require_hydrated_description=require_hydrated_description,
            fine_tuned_server_url=fine_tuned_server_url,
        )

        if row is None:
            dropped_count += 1
            print("    not ranked: no description could be read for this posting")
            continue

        processed_rows.append(row)

        if checkpoint_path is not None:
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame(processed_rows).to_csv(checkpoint_path, index=False)

        if delay_seconds > 0:
            time.sleep(delay_seconds)

    return processed_rows, dropped_count


def build_snapshot_run_summary(
    *,
    raw_jobs: list[dict[str, object]],
    processed_rows: list[dict[str, object]],
    started_at: datetime,
    output_path: Path,
    validation_errors: list[str],
    dropped_count: int = 0,
) -> object:
    hydration_counts = Counter(
        metadata_text(row.get("description_hydration_provider"), default="unknown")
        for row in processed_rows
    )
    skill_covered_count = sum(
        1
        for row in processed_rows
        if metadata_text(row.get("skills_text"))
    )
    skill_coverage = (
        round(skill_covered_count / len(processed_rows), 3)
        if processed_rows
        else 0.0
    )

    return build_single_stage_run_summary(
        source_type="early_career_global_build",
        started_at=started_at,
        completed_at=current_utc_time(),
        raw_job_count=len(raw_jobs),
        processed_job_count=len(processed_rows),
        errors=validation_errors,
        metadata={
            "label_counts": dict(
                Counter(row["skill_extraction_provider"] for row in processed_rows)
            ),
            "output_path": str(output_path),
            "hydration_provider_counts": dict(hydration_counts),
            "skill_covered_count": skill_covered_count,
            "skill_coverage": skill_coverage,
            "dropped_without_description_count": dropped_count,
        },
    )


def main(
    *,
    input_path: Path = DEFAULT_INPUT_PATH,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    summary_path: Path | None = None,
    summary_markdown_path: Path | None = None,
    hydrate_descriptions: bool = True,
    min_hydrated_chars: int = 500,
    timeout_seconds: int = 5,
    delay_seconds: float = 0.0,
    require_hydrated_description: bool = True,
    fine_tuned_server_url: str | None = None,
) -> None:
    started_at = current_utc_time()
    raw_jobs_df = pd.read_csv(input_path)
    raw_jobs = raw_jobs_df.to_dict(orient="records")
    # Read before processing starts: each finished row is checkpointed over
    # this same file, so the previous labels are gone once the loop begins.
    existing_rows = load_existing_extractions(output_path)
    processed_rows, dropped_count = process_early_career_jobs(
        raw_jobs,
        existing_rows=existing_rows,
        hydrate_descriptions=hydrate_descriptions,
        min_hydrated_chars=min_hydrated_chars,
        timeout_seconds=timeout_seconds,
        delay_seconds=delay_seconds,
        checkpoint_path=output_path,
        require_hydrated_description=require_hydrated_description,
        fine_tuned_server_url=fine_tuned_server_url,
    )
    validation_errors = validate_job_records(processed_rows)
    summary = build_snapshot_run_summary(
        raw_jobs=raw_jobs,
        processed_rows=processed_rows,
        started_at=started_at,
        output_path=output_path,
        validation_errors=validation_errors,
        dropped_count=dropped_count,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(processed_rows).to_csv(output_path, index=False)

    if summary_path is not None:
        write_run_summary(summary, summary_path)

    if summary_markdown_path is not None:
        write_markdown_run_summary(summary, summary_markdown_path)

    print(f"\nProcessed {len(processed_rows)} early-career postings.")

    if dropped_count:
        print(
            f"Left {dropped_count} postings out of the ranking: no description "
            "could be read for them."
        )
    print(f"Saved processed dataset to {output_path}.")
    print()
    print(build_markdown_run_summary(summary))

    # Single bad postings are listed in the summary above and dropped by
    # validate_jobs_snapshot.py. Only keeping nothing at all is a failure.
    if not processed_rows:
        raise ValueError("No early-career posting could be read.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build the packaged global early-career jobs dataset."
    )
    parser.add_argument(
        "--input-path",
        type=Path,
        default=DEFAULT_INPUT_PATH,
    )
    parser.add_argument(
        "--output-path",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
    )
    parser.add_argument("--summary-path", type=Path)
    parser.add_argument("--summary-markdown-path", type=Path)
    parser.add_argument(
        "--skip-hydration",
        action="store_true",
        help="Use Simplify index descriptions without fetching apply pages.",
    )
    parser.add_argument("--min-hydrated-chars", type=int, default=500)
    parser.add_argument(
        "--keep-unhydrated",
        action="store_true",
        help=(
            "Keep postings whose description could not be read. They carry the "
            "index summary rather than a job description, so they are dropped "
            "by default."
        ),
    )
    parser.add_argument("--timeout-seconds", type=int, default=5)
    parser.add_argument("--delay-seconds", type=float, default=0.0)
    parser.add_argument(
        "--fine-tuned-server-url",
        help=(
            "Where llama-server is running the fine-tuned model. Without it, "
            "postings Groq has not labelled get the dictionary alone."
        ),
    )
    arguments = parser.parse_args()

    main(
        input_path=arguments.input_path,
        output_path=arguments.output_path,
        summary_path=arguments.summary_path,
        summary_markdown_path=arguments.summary_markdown_path,
        hydrate_descriptions=not arguments.skip_hydration,
        min_hydrated_chars=arguments.min_hydrated_chars,
        timeout_seconds=arguments.timeout_seconds,
        delay_seconds=arguments.delay_seconds,
        require_hydrated_description=not arguments.keep_unhydrated,
        fine_tuned_server_url=arguments.fine_tuned_server_url,
    )
