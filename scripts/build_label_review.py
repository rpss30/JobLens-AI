"""Build a page for checking skill labels by hand.

Every score so far treats Groq as right, which cannot show where Groq is wrong.
This picks postings at random and lists the skills found by Groq and by the
dictionary, for a person to accept or reject against the text.

The page does not say which extractor suggested a skill, and nothing is ticked
beforehand, because either would nudge the reviewer towards agreeing. Its
download is an evaluation file, so the answers are scored with:

    python scripts/evaluate_skill_extraction.py --evaluation-path <file> \\
        --minimum-average-recall 0 --minimum-average-precision 0

The two zeros turn off limits that were measured on the 12 packaged cases.

Postings checked here are for testing only. load_training_examples in
collect_training_examples.py keeps them out of training.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path
from typing import Iterable


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from scripts.collect_training_examples import (
    DEFAULT_OUTPUT_PATH as DEFAULT_EXAMPLES_PATH,
    load_examples,
)
from src.processing.job_processor import extract_skills
from src.skill_extraction.normalizer import normalize_skill_key

TEMPLATE_PATH = ROOT_DIR / "scripts" / "label_review_template.html"
DEFAULT_PAGE_PATH = ROOT_DIR / "data" / "evaluation" / "label_review.html"
DEFAULT_COUNT = 50
# Any fixed number works. It makes a rebuilt page ask about the same postings.
SAMPLE_SEED = 2026


def choose_postings(
    examples: Iterable[dict[str, object]],
    *,
    count: int,
) -> list[dict[str, object]]:
    """Pick postings at random, one per company.

    The order is random too, so stopping early still leaves a fair sample.
    """
    shuffled = sorted(examples, key=lambda example: str(example["job_id"]))
    random.Random(SAMPLE_SEED).shuffle(shuffled)  # nosec B311
    first_by_company: dict[str, dict[str, object]] = {}

    for example in shuffled:
        first_by_company.setdefault(str(example["company"]), example)

    return list(first_by_company.values())[:count]


def list_candidates(example: dict[str, object]) -> list[str]:
    """Return both extractors' skills once each, in the order they are read."""
    description = str(example["description"])
    names: dict[str, str] = {}

    for skill in [*example["skills"], *extract_skills(description)]:
        names.setdefault(normalize_skill_key(skill), skill)

    def reading_order(skill: str) -> tuple[bool, int, str]:
        # Whole words only, or "c" would be found inside almost any word.
        match = re.search(
            rf"(?<![\w+#]){re.escape(skill)}(?![\w+#])",
            description,
            re.IGNORECASE,
        )
        return match is None, match.start() if match else 0, skill

    return sorted(names.values(), key=reading_order)


def build_review_page(examples: Iterable[dict[str, object]]) -> str:
    postings = [
        {
            "id": example["job_id"],
            "title": example["title"],
            "company": example["company"],
            "description": example["description"],
            "candidates": list_candidates(example),
        }
        for example in examples
    ]
    # Escaped so a posting containing "</script>" cannot end the data early.
    data = json.dumps(postings, ensure_ascii=False).replace("<", "\\u003c")

    return TEMPLATE_PATH.read_text(encoding="utf-8").replace(
        "__POSTINGS__", data
    )


def main(*, examples_path: Path, page_path: Path, count: int) -> None:
    postings = choose_postings(load_examples(examples_path).values(), count=count)
    page_path.parent.mkdir(parents=True, exist_ok=True)
    page_path.write_text(build_review_page(postings), encoding="utf-8")
    print(f"Wrote {len(postings)} postings to {page_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build a page for checking skill labels by hand."
    )
    parser.add_argument("--examples-path", type=Path, default=DEFAULT_EXAMPLES_PATH)
    parser.add_argument("--page-path", type=Path, default=DEFAULT_PAGE_PATH)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    arguments = parser.parse_args()

    main(
        examples_path=arguments.examples_path,
        page_path=arguments.page_path,
        count=arguments.count,
    )
