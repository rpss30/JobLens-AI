"""Run the offline skill extraction evaluation dataset.

By default this scores the deterministic dictionary extractor, which is the
fallback used when Groq is unavailable or returns nothing. The thresholds are
floors measured against the current implementation, not aspirations: the
extractor is a pure function, so any drop is a real regression rather than
noise. Raise them when the extractor improves; do not lower them to make a
change pass.

`--provider groq` scores the hosted extractor against the same cases instead,
which is what makes a replacement comparable. A hosted model answers over the
network and need not repeat itself exactly, so those runs report their numbers
without gating on them, and they are not part of the offline suite.

Known weaknesses the dataset records rather than hides: acronym aliases such as
ML and RAG, framework names carrying version numbers, multi-word practices like
infrastructure as code, and language names appearing inside company names.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path
from typing import Callable


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from src.processing.job_processor import extract_skills
from src.skill_extraction.evaluation import (
    DEFAULT_EVALUATION_PATH,
    SkillExtractionEvalResult,
    evaluate_skill_extractor,
    load_skill_extraction_eval_cases,
)


SkillExtractor = Callable[[str, str], list[str]]

DICTIONARY_PROVIDER = "dictionary"
GROQ_PROVIDER = "groq"
SAVED_GROQ_PROVIDER = "saved_groq"


def build_dictionary_extractor() -> SkillExtractor:
    return lambda title, description: extract_skills(description)


def build_groq_extractor() -> SkillExtractor:
    # Imported here so that scoring the dictionary never needs a Groq client
    # or an API key, which is what lets the offline suite run this script.
    from src.skill_extraction.groq_extractor import extract_skills_with_groq

    def extract(title: str, description: str) -> list[str]:
        return list(extract_skills_with_groq(title, description).skills)

    return extract


def build_saved_groq_extractor() -> SkillExtractor:
    """Score the labels Groq has already given, which costs no quota.

    Only works on postings in the training file, such as the hand-checked ones.
    """
    from scripts.collect_training_examples import DEFAULT_OUTPUT_PATH, load_examples

    skills_by_text = {
        example["description"]: example["skills"]
        for example in load_examples(DEFAULT_OUTPUT_PATH).values()
    }

    return lambda title, description: list(skills_by_text[description])


PROVIDER_BUILDERS: dict[str, Callable[[], SkillExtractor]] = {
    DICTIONARY_PROVIDER: build_dictionary_extractor,
    GROQ_PROVIDER: build_groq_extractor,
    SAVED_GROQ_PROVIDER: build_saved_groq_extractor,
}


def time_each_call(extractor: SkillExtractor, durations: list[float]) -> SkillExtractor:
    """Wrap an extractor so each call's wall time is recorded.

    Latency is half of what decides whether a local model is worth running in
    place of a hosted one, and it costs nothing to measure while the accuracy
    run is happening anyway.
    """

    def timed(title: str, description: str) -> list[str]:
        started = time.perf_counter()

        try:
            return extractor(title, description)
        finally:
            durations.append(time.perf_counter() - started)

    return timed


def build_eval_markdown_summary(
    result: SkillExtractionEvalResult,
    *,
    minimum_average_recall: float,
    minimum_average_precision: float,
    provider: str = DICTIONARY_PROVIDER,
    durations: list[float] | None = None,
) -> str:
    gated = provider == DICTIONARY_PROVIDER
    lines = [
        "## Skill Extraction Evaluation",
        "",
        f"- Provider: **{provider}**",
        f"- Cases: **{result.case_count}**",
    ]

    if gated:
        lines += [
            f"- Average recall: **{result.average_recall:.1%}** "
            f"(minimum {minimum_average_recall:.1%})",
            f"- Average precision: **{result.average_precision:.1%}** "
            f"(minimum {minimum_average_precision:.1%})",
        ]
    else:
        lines += [
            f"- Average recall: **{result.average_recall:.1%}**",
            f"- Average precision: **{result.average_precision:.1%}**",
        ]

    lines.append(f"- Average F1: **{result.average_f1:.1%}**")

    if durations:
        lines.append(
            f"- Median latency: **{statistics.median(durations):.2f}s** "
            f"per posting"
        )

    if not gated:
        lines.append(
            f"- Reported only: the `{provider}` floors are not measured, "
            "so this run gates on nothing."
        )

    lines += [
        "",
        "| Case | Recall | Precision | Missing skills | Unexpected skills |",
        "| --- | ---: | ---: | --- | --- |",
    ]

    for case_result in result.case_results:
        missing_skills = (
            ", ".join(case_result.missing_skills)
            if case_result.missing_skills
            else "None"
        )
        unexpected_skills = (
            ", ".join(case_result.unexpected_skills)
            if case_result.unexpected_skills
            else "None"
        )
        lines.append(
            f"| `{case_result.id}` | {case_result.recall:.1%} | "
            f"{case_result.precision:.1%} | {missing_skills} | "
            f"{unexpected_skills} |"
        )

    return "\n".join(lines) + "\n"


# Floors, not targets. Measured at 70.4% recall and 95.0% precision over the
# 12 packaged cases; the headroom exists so that adding a deliberately hard case
# does not trip the gate, since a new case can legitimately lower the average.
# A drop past these means the extractor changed, and the numbers above should be
# re-measured and updated in the same commit.
#
# They describe the dictionary alone. Another provider scored against the same
# cases is reported rather than gated, because a floor nobody has measured
# would either pass everything or fail honest work.
MINIMUM_AVERAGE_RECALL = 0.65
MINIMUM_AVERAGE_PRECISION = 0.90


def main(
    *,
    evaluation_path: Path = DEFAULT_EVALUATION_PATH,
    minimum_average_recall: float = MINIMUM_AVERAGE_RECALL,
    minimum_average_precision: float = MINIMUM_AVERAGE_PRECISION,
    summary_path: Path | None = None,
    provider: str = DICTIONARY_PROVIDER,
) -> None:
    builder = PROVIDER_BUILDERS.get(provider)

    if builder is None:
        raise ValueError(
            f"Unknown provider '{provider}'. "
            f"Choose one of: {', '.join(sorted(PROVIDER_BUILDERS))}."
        )

    durations: list[float] = []
    cases = load_skill_extraction_eval_cases(evaluation_path)
    result = evaluate_skill_extractor(
        cases,
        time_each_call(builder(), durations),
    )
    summary = build_eval_markdown_summary(
        result,
        minimum_average_recall=minimum_average_recall,
        minimum_average_precision=minimum_average_precision,
        provider=provider,
        durations=durations,
    )

    print(summary)

    if summary_path is not None:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(summary, encoding="utf-8")

    if provider != DICTIONARY_PROVIDER:
        return

    if result.average_recall < minimum_average_recall:
        raise ValueError(
            "Skill extraction evaluation failed: "
            f"average recall {result.average_recall:.1%} is below "
            f"{minimum_average_recall:.1%}."
        )

    if result.average_precision < minimum_average_precision:
        raise ValueError(
            "Skill extraction evaluation failed: "
            f"average precision {result.average_precision:.1%} is below "
            f"{minimum_average_precision:.1%}."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Evaluate skill extraction against the packaged sample cases."
    )
    parser.add_argument(
        "--provider",
        choices=sorted(PROVIDER_BUILDERS),
        default=DICTIONARY_PROVIDER,
        help=(
            "Which extractor to score. The default is gated against measured "
            "floors; every other provider is reported only."
        ),
    )
    parser.add_argument(
        "--evaluation-path",
        type=Path,
        default=DEFAULT_EVALUATION_PATH,
    )
    parser.add_argument(
        "--minimum-average-recall",
        type=float,
        default=MINIMUM_AVERAGE_RECALL,
    )
    parser.add_argument(
        "--minimum-average-precision",
        type=float,
        default=MINIMUM_AVERAGE_PRECISION,
    )
    parser.add_argument("--summary-path", type=Path)
    arguments = parser.parse_args()

    main(
        evaluation_path=arguments.evaluation_path,
        minimum_average_recall=arguments.minimum_average_recall,
        minimum_average_precision=arguments.minimum_average_precision,
        summary_path=arguments.summary_path,
        provider=arguments.provider,
    )
