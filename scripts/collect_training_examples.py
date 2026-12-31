"""Save every Groq-labelled posting to a file that outlives the posting.

The packaged datasets are rebuilt every week and drop jobs that have expired,
which is right for a job board and wrong for a training set: the label was
paid for, and the text is as useful to learn from after the job has closed.

One example is kept per posting. If a posting is rewritten and labelled again,
the newer text and label replace the older pair together, since a label only
describes the text it was read from.

Run this after labelling and before the next weekly refresh.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from src.ingestion.canada_locations import text_or_blank
from src.processing.job_processor import normalize_text
from src.skill_extraction.evaluation import (
    HAND_CHECKED_PATH,
    load_skill_extraction_eval_cases,
)

GROQ_PROVIDER = "groq"
DEFAULT_DATASET_PATHS = [
    ROOT_DIR / "data" / "processed" / "early_career_global_jobs.csv",
    ROOT_DIR / "data" / "processed" / "canada_jobs_snapshot.csv",
]
DEFAULT_OUTPUT_PATH = (
    ROOT_DIR / "data" / "training" / "skill_extraction_examples.jsonl"
)


def load_examples(path: Path) -> dict[str, dict[str, object]]:
    """Return the examples already saved, keyed by posting id."""
    if not path.exists():
        return {}

    with path.open(encoding="utf-8") as handle:
        examples = [json.loads(line) for line in handle]

    return {str(example["job_id"]): example for example in examples}


def load_training_examples(path: Path) -> list[dict[str, object]]:
    """Return the examples a model may learn from.

    The file also holds Groq's labels for the hand-checked postings, which are
    needed to score Groq. Training on those would test the model on postings it
    had already seen, so anything that trains must read the file through here.
    """
    hand_checked_texts = {
        normalize_text(case.description)
        for case in load_skill_extraction_eval_cases(HAND_CHECKED_PATH)
    }

    return [
        example
        for example in load_examples(path).values()
        if normalize_text(example["description"]) not in hand_checked_texts
    ]


def build_example(row: pd.Series) -> dict[str, object]:
    """Keep the text, its label, and enough to say where the label came from."""
    confidence = row.get("skill_extraction_confidence")

    return {
        "job_id": str(row["job_id"]),
        "title": text_or_blank(row.get("title")),
        "company": text_or_blank(row.get("company")),
        "role_category": text_or_blank(row.get("role_category")),
        "description": text_or_blank(row.get("description")),
        # The CSV holds the list as its printed form.
        "skills": ast.literal_eval(row["extracted_skills"]),
        "model": text_or_blank(row.get("skill_extraction_model")),
        "prompt_version": text_or_blank(row.get("skill_extraction_prompt_version")),
        "confidence": None if pd.isna(confidence) else float(confidence),
    }


def main(*, dataset_paths: list[Path], output_path: Path) -> None:
    examples = load_examples(output_path)
    already_saved = len(examples)
    held_out_texts = [
        normalize_text(case.description)
        for case in load_skill_extraction_eval_cases()
    ]

    for dataset_path in dataset_paths:
        jobs_df = pd.read_csv(dataset_path)
        labelled = jobs_df[jobs_df["skill_extraction_provider"] == GROQ_PROVIDER]
        held_out_count = 0

        for _, row in labelled.iterrows():
            example = build_example(row)
            text = normalize_text(example["description"])

            # The evaluation cases are held out. Training on one would score
            # the model on an answer it had already been shown.
            if any(held_out in text for held_out in held_out_texts):
                held_out_count += 1
                continue

            examples[example["job_id"]] = example

        print(
            f"{dataset_path.name}: {len(labelled)} Groq labels, "
            f"{held_out_count} left out as evaluation text"
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as handle:
        for example in examples.values():
            handle.write(json.dumps(example, ensure_ascii=False) + "\n")

    print(
        f"{output_path.name}: {len(examples)} examples, "
        f"{len(examples) - already_saved} new"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Save Groq-labelled postings as lasting training examples."
    )
    parser.add_argument(
        "--dataset-path",
        type=Path,
        action="append",
        help="A labelled dataset. Repeat for several; defaults to both packaged ones.",
    )
    parser.add_argument("--output-path", type=Path, default=DEFAULT_OUTPUT_PATH)
    arguments = parser.parse_args()

    main(
        dataset_paths=arguments.dataset_path or DEFAULT_DATASET_PATHS,
        output_path=arguments.output_path,
    )
