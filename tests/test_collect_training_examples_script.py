import json

import pandas as pd

from scripts import collect_training_examples
from src.processing.job_processor import normalize_text
from src.skill_extraction.evaluation import (
    HAND_CHECKED_PATH,
    load_skill_extraction_eval_cases,
)


def labelled_row(job_id: str, **overrides) -> dict[str, object]:
    row = {
        "job_id": job_id,
        "title": "Software Engineer New Grad",
        "company": "ExampleCo",
        "role_category": "Software Engineering",
        "description": f"Build APIs with Python for {job_id}.",
        "extracted_skills": "['python', 'api design']",
        "skill_extraction_provider": "groq",
        "skill_extraction_model": "openai/gpt-oss-120b",
        "skill_extraction_prompt_version": "skill-extraction-v2",
        "skill_extraction_confidence": 0.9,
    }
    row.update(overrides)
    return row


def collect(tmp_path, *rows: dict[str, object]) -> dict[str, dict[str, object]]:
    """Collect from a dataset holding these rows; return the file by job id."""
    dataset_path = tmp_path / "jobs.csv"
    output_path = tmp_path / "training" / "examples.jsonl"
    pd.DataFrame(rows).to_csv(dataset_path, index=False)
    collect_training_examples.main(
        dataset_paths=[dataset_path], output_path=output_path
    )

    with output_path.open(encoding="utf-8") as handle:
        examples = [json.loads(line) for line in handle]

    assert len({example["job_id"] for example in examples}) == len(examples)
    return {example["job_id"]: example for example in examples}


def test_only_groq_labels_are_collected_with_where_they_came_from(tmp_path) -> None:
    examples = collect(
        tmp_path,
        labelled_row("scored"),
        # The first 64 labels were saved without their confidence.
        labelled_row("unscored", skill_extraction_confidence=None),
        labelled_row(
            "dictionary", skill_extraction_provider="deterministic_skill_dictionary"
        ),
    )

    assert set(examples) == {"scored", "unscored"}
    assert examples["scored"]["skills"] == ["python", "api design"]
    assert examples["scored"]["description"] == "Build APIs with Python for scored."
    assert examples["scored"]["model"] == "openai/gpt-oss-120b"
    assert examples["scored"]["prompt_version"] == "skill-extraction-v2"
    assert examples["scored"]["confidence"] == 0.9
    assert examples["unscored"]["confidence"] is None


def test_an_example_outlives_its_posting_and_a_newer_label_replaces_it(
    tmp_path,
) -> None:
    """The datasets drop expired jobs; a training set should not."""
    collect(tmp_path, labelled_row("expires"), labelled_row("rewritten"))

    examples = collect(
        tmp_path,
        labelled_row(
            "rewritten",
            description="Build pipelines with SQL.",
            extracted_skills="['sql']",
        ),
    )

    assert examples["expires"]["skills"] == ["python", "api design"]
    assert examples["rewritten"]["description"] == "Build pipelines with SQL."
    assert examples["rewritten"]["skills"] == ["sql"]


def test_held_out_evaluation_text_is_never_collected(tmp_path) -> None:
    held_out = load_skill_extraction_eval_cases()[0].description

    examples = collect(
        tmp_path,
        labelled_row("ordinary"),
        labelled_row("copied", description=held_out),
        labelled_row("embedded", description=f"About us.\n{held_out.upper()}\nApply."),
    )

    assert set(examples) == {"ordinary"}


def test_the_saved_training_file_holds_no_evaluation_text() -> None:
    """Checks the file itself, which could also be edited by hand."""
    examples = collect_training_examples.load_examples(
        collect_training_examples.DEFAULT_OUTPUT_PATH
    )
    held_out = [
        normalize_text(case.description) for case in load_skill_extraction_eval_cases()
    ]

    assert examples
    assert not [
        job_id
        for job_id, example in examples.items()
        if any(text in normalize_text(example["description"]) for text in held_out)
    ]


def test_training_examples_leave_out_the_hand_checked_postings():
    hand_checked = {
        normalize_text(case.description)
        for case in load_skill_extraction_eval_cases(HAND_CHECKED_PATH)
    }
    everything = collect_training_examples.load_examples(
        collect_training_examples.DEFAULT_OUTPUT_PATH
    )

    training = collect_training_examples.load_training_examples(
        collect_training_examples.DEFAULT_OUTPUT_PATH
    )

    assert 0 < len(training) < len(everything)
    assert not hand_checked & {
        normalize_text(example["description"]) for example in training
    }
