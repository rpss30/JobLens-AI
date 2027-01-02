"""Suggest skills to add to the dictionary, using the labels Groq has given.

The dictionary is the backup when Groq is unavailable. Groq keeps naming skills
it does not hold, but adding all of them would make it worse: the dictionary
matches words without reading the sentence, so a skill whose name is also an
ordinary word would be found where nobody asked for it.

A skill is suggested when it was labelled in enough postings and, in most of
the postings that mention its name, Groq agreed that it was a skill.

This only prints a list. Nothing is added until someone puts it in
src/config/skills.py. The hand-checked postings are left out, because a list
chosen with their help would score better on them than it does elsewhere.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from scripts.collect_training_examples import (
    DEFAULT_OUTPUT_PATH,
    load_training_examples,
)
from src.config.skills import TECH_SKILLS
from src.processing.job_processor import mentions_skill, normalize_text
from src.skill_extraction.normalizer import normalize_skill_key

DEFAULT_MINIMUM_POSTINGS = 3
DEFAULT_MINIMUM_AGREEMENT = 0.7


@dataclass(frozen=True)
class Suggestion:
    skill: str
    mentioned: int
    labelled: int

    @property
    def agreement(self) -> float:
        return self.labelled / self.mentioned


def suggest_skills(
    examples: Iterable[dict[str, object]],
    *,
    dictionary: Iterable[str] = TECH_SKILLS,
    minimum_postings: int = DEFAULT_MINIMUM_POSTINGS,
    minimum_agreement: float = DEFAULT_MINIMUM_AGREEMENT,
) -> list[Suggestion]:
    """Return missing skills worth reviewing, most common first."""
    known = {normalize_skill_key(skill) for skill in dictionary}

    # Keyed by text, so an advert posted several times counts once.
    unique_examples = {
        normalize_text(example["description"]): example for example in examples
    }
    postings = [
        (
            str(example["description"]),
            {normalize_text(skill) for skill in example["skills"]},
        )
        for example in unique_examples.values()
    ]
    label_counts = Counter(
        skill for _, labels in postings for skill in labels
    )
    suggestions = []

    for skill, label_count in label_counts.items():
        if label_count < minimum_postings or normalize_skill_key(skill) in known:
            continue

        labels_where_mentioned = [
            labels
            for text, labels in postings
            if mentions_skill(skill, text)
        ]
        labelled = sum(skill in labels for labels in labels_where_mentioned)

        if labelled < minimum_postings:
            continue

        suggestion = Suggestion(skill, len(labels_where_mentioned), labelled)

        if suggestion.agreement >= minimum_agreement:
            suggestions.append(suggestion)

    return sorted(suggestions, key=lambda item: (-item.labelled, item.skill))


def main(
    *,
    examples_path: Path,
    minimum_postings: int,
    minimum_agreement: float,
) -> None:
    examples = load_training_examples(examples_path)
    suggestions = suggest_skills(
        examples,
        minimum_postings=minimum_postings,
        minimum_agreement=minimum_agreement,
    )

    print(f"{len(suggestions)} suggestions from {len(examples)} labelled postings\n")
    print("| Skill | Postings naming it | Groq agreed |")
    print("| --- | ---: | ---: |")

    for item in suggestions:
        print(f"| {item.skill} | {item.mentioned} | {item.agreement:.0%} |")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Suggest dictionary skills from Groq-labelled postings."
    )
    parser.add_argument("--examples-path", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument(
        "--minimum-postings", type=int, default=DEFAULT_MINIMUM_POSTINGS
    )
    parser.add_argument(
        "--minimum-agreement", type=float, default=DEFAULT_MINIMUM_AGREEMENT
    )
    arguments = parser.parse_args()

    main(
        examples_path=arguments.examples_path,
        minimum_postings=arguments.minimum_postings,
        minimum_agreement=arguments.minimum_agreement,
    )
