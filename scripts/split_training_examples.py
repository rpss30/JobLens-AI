"""Split the labelled postings into what a model learns from and is checked on.

Training is what the model learns from. Validation is a small set checked during
training: once the model stops improving there, more training only makes it
memorise. The hand-checked postings are a third set, for the final score only,
and never appear here.

Near-copies are dropped first, because employers repost one advert for several
cities, and a model tested on a copy of a posting it learned has seen the answer.
Each company goes to one side only, since its postings share their wording.

Once the split exists, new postings only ever join training. Validation stays as
it was, so that two models can be compared on the same postings.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from scripts.collect_training_examples import (
    DEFAULT_OUTPUT_PATH as DEFAULT_EXAMPLES_PATH,
    load_training_examples,
)
from src.processing.job_processor import normalize_text
from src.skill_extraction.evaluation import (
    HAND_CHECKED_PATH,
    load_skill_extraction_eval_cases,
)

DEFAULT_OUTPUT_DIR = ROOT_DIR / "data" / "training"
PHRASE_WORDS = 5
NEAR_COPY_OVERLAP = 0.9
VALIDATION_SHARE = 0.15
# Any fixed number works. It makes a rebuilt split identical.
SPLIT_SEED = 2026


def phrases_in(text: str) -> set[tuple[str, ...]]:
    """Return every run of five words, which is what two copies share."""
    words = normalize_text(text).split()
    return {
        tuple(words[start : start + PHRASE_WORDS])
        for start in range(max(1, len(words) - PHRASE_WORDS + 1))
    }


def is_near_copy(
    phrases: set[tuple[str, ...]],
    others: Iterable[set[tuple[str, ...]]],
) -> bool:
    """Compared with the shorter text, so a copy with extras still counts."""
    return any(
        len(phrases & other) / min(len(phrases), len(other)) >= NEAR_COPY_OVERLAP
        for other in others
    )


def drop_near_copies(
    examples: Iterable[dict[str, object]],
    *,
    test_texts: Iterable[str],
) -> list[dict[str, object]]:
    """Keep postings unlike every test posting and every one kept before."""
    seen = [phrases_in(text) for text in test_texts]
    kept = []

    for example in examples:
        phrases = phrases_in(str(example["description"]))

        if not is_near_copy(phrases, seen):
            seen.append(phrases)
            kept.append(example)

    return kept


def split_by_company(
    examples: Iterable[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Return training and validation, with no company in both."""
    by_company: dict[str, list[dict[str, object]]] = defaultdict(list)

    for example in sorted(examples, key=lambda example: str(example["job_id"])):
        by_company[str(example["company"])].append(example)

    companies = sorted(by_company)
    random.Random(SPLIT_SEED).shuffle(companies)  # nosec B311
    validation_size = round(
        sum(len(postings) for postings in by_company.values()) * VALIDATION_SHARE
    )
    training: list[dict[str, object]] = []
    validation: list[dict[str, object]] = []

    for company in companies:
        postings = by_company[company]
        fits = len(validation) + len(postings) <= validation_size
        (validation if fits else training).extend(postings)

    return training, validation


def add_new_postings(
    examples: Iterable[dict[str, object]],
    training: list[dict[str, object]],
    validation: list[dict[str, object]],
    *,
    test_texts: Iterable[str],
) -> list[dict[str, object]]:
    """Return training with every new posting that is safe to learn from."""
    used = {example["job_id"] for example in training + validation}
    validation_companies = {example["company"] for example in validation}
    new = [
        example
        for example in examples
        if example["job_id"] not in used
        and example["company"] not in validation_companies
    ]
    used_texts = [str(example["description"]) for example in training + validation]

    return training + drop_near_copies(new, test_texts=[*test_texts, *used_texts])


def read_split(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []

    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def describe(name: str, examples: list[dict[str, object]]) -> str:
    companies = {example["company"] for example in examples}
    roles = Counter(str(example["role_category"]) for example in examples)
    role_text = ", ".join(f"{role} {count}" for role, count in roles.most_common())
    return f"{name}: {len(examples)} postings, {len(companies)} companies ({role_text})"


def main(*, examples_path: Path, output_dir: Path) -> None:
    examples = load_training_examples(examples_path)
    test_texts = [
        case.description
        for case in load_skill_extraction_eval_cases(HAND_CHECKED_PATH)
    ]
    training = read_split(output_dir / "train.jsonl")
    validation = read_split(output_dir / "validation.jsonl")

    if validation:
        before = len(training)
        training = add_new_postings(
            examples, training, validation, test_texts=test_texts
        )
        print(f"{len(training) - before} new postings added to training")
    else:
        kept = drop_near_copies(examples, test_texts=test_texts)
        training, validation = split_by_company(kept)
        print(
            f"{len(examples)} examples, "
            f"{len(examples) - len(kept)} near-copies dropped"
        )

    output_dir.mkdir(parents=True, exist_ok=True)

    for name, postings in (("train", training), ("validation", validation)):
        path = output_dir / f"{name}.jsonl"

        with path.open("w", encoding="utf-8") as handle:
            for example in postings:
                handle.write(json.dumps(example, ensure_ascii=False) + "\n")

        print(describe(name, postings))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Split labelled postings into training and validation sets."
    )
    parser.add_argument("--examples-path", type=Path, default=DEFAULT_EXAMPLES_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    arguments = parser.parse_args()

    main(examples_path=arguments.examples_path, output_dir=arguments.output_dir)
