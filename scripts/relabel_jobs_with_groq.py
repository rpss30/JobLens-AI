"""Re-label a packaged dataset's skills with the hosted Groq extractor.

The packaged datasets are labelled by the deterministic dictionary, which is
the fallback rather than the best extractor available. Measured on the
hand-labelled cases the dictionary reaches 78.1% recall against Groq's 88.1%
at the same precision, so the labels a distillation trains on should come
from the stronger one.

Three things this has to respect, because the account allows 200,000 tokens
a day and one full pass over both datasets costs about 549,000:

- A token budget it stops at, estimated before each call rather than after.
- A checkpoint written after every posting, so a run that stops has spent
  nothing it cannot keep.
- Resumption: a posting already carrying a Groq label is skipped, so the
  next day's run continues rather than starting again.

Postings are taken in the order they are most worth paying for: the ones the
dictionary found nothing in first, since whatever Groq finds there is the
largest disagreement between the two and the most informative to hand-check.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT_DIR))

from src.ingestion.canada_locations import text_or_blank
from src.skill_extraction.schema import DESCRIPTION_CHARACTER_BUDGET

GROQ_PROVIDER = "groq"
DEFAULT_TOKEN_BUDGET = 150_000
# Measured rather than guessed: the Canada refresh of 61 postings was
# predicted at ~131,000 tokens this way and consumed about that.
PROMPT_OVERHEAD_TOKENS = 800
CHARACTERS_PER_TOKEN = 4


def estimate_tokens(description: str) -> int:
    """Estimate what one posting will cost, before paying for it."""
    shown = min(len(text_or_blank(description)), DESCRIPTION_CHARACTER_BUDGET)

    return int(shown / CHARACTERS_PER_TOKEN) + PROMPT_OVERHEAD_TOKENS


def needs_relabelling(row: pd.Series) -> bool:
    """Whether this posting still carries a label from something else."""
    return text_or_blank(row.get("skill_extraction_provider")).strip() != GROQ_PROVIDER


def relabelling_priority(row: pd.Series) -> tuple[int, int, int]:
    """Order postings by how much a Groq label is worth paying for.

    A posting the dictionary found nothing in looks like the biggest
    disagreement, and it was ordered first on that reasoning. Measured, it
    is the opposite: those postings are boilerplate that cleared the length
    threshold without carrying a job description — a careers landing page in
    French, a list of section headings whose bodies never rendered. Groq
    returns nothing from them too, because there is nothing in them. They go
    last, and should probably leave the dataset altogether.

    Among postings with real content, the fewer skills the dictionary found
    the more a stronger extractor stands to add. Shorter descriptions break
    the tie, since they buy more labels from the same budget.
    """
    skills = [s for s in text_or_blank(row.get("skills_text")).split(",") if s.strip()]
    found_nothing = 1 if not skills else 0

    return found_nothing, len(skills), len(text_or_blank(row.get("description")))


def main(
    *,
    dataset_path: Path,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    delay_seconds: float = 1.0,
    dry_run: bool = False,
) -> None:
    from scripts.build_canada_jobs_snapshot import extract_skills_groq_first

    jobs_df = pd.read_csv(dataset_path)

    # A column that is empty in every row is read back as float64, and pandas
    # refuses to write text into it. The confidence is a number, and is listed
    # so that the column exists before a row is written to it.
    for column in (
        "extracted_skills",
        "skills_text",
        "skill_extraction_provider",
        "skill_extraction_model",
        "skill_extraction_prompt_version",
        "skill_extraction_confidence",
        "skill_extraction_error",
    ):
        if column not in jobs_df.columns:
            jobs_df[column] = ""

        jobs_df[column] = jobs_df[column].astype("object")

    pending = [
        index for index, row in jobs_df.iterrows() if needs_relabelling(row)
    ]
    pending.sort(key=lambda index: relabelling_priority(jobs_df.loc[index]))

    already = len(jobs_df) - len(pending)
    print(f"{dataset_path}: {len(jobs_df)} postings, {already} already Groq-labelled")
    print(f"budget {token_budget:,} tokens\n")

    spent = 0
    relabelled = 0
    planned = 0

    for index in pending:
        row = jobs_df.loc[index]
        cost = estimate_tokens(row.get("description"))

        if spent + cost > token_budget:
            print(
                f"\nStopping before '{str(row.get('title'))[:40]}': "
                f"it would take this run past its budget."
            )
            break

        if dry_run:
            planned += 1
            spent += cost
            continue

        result = extract_skills_groq_first(
            title=text_or_blank(row.get("title")),
            description=text_or_blank(row.get("description")),
        )
        spent += cost

        if result.provider == GROQ_PROVIDER:
            jobs_df.at[index, "extracted_skills"] = str(list(result.skills))
            jobs_df.at[index, "skills_text"] = ", ".join(result.skills)
            jobs_df.at[index, "skill_extraction_provider"] = GROQ_PROVIDER
            jobs_df.at[index, "skill_extraction_model"] = result.model
            jobs_df.at[index, "skill_extraction_prompt_version"] = result.prompt_version
            jobs_df.at[index, "skill_extraction_confidence"] = result.confidence
            jobs_df.at[index, "skill_extraction_error"] = ""
            relabelled += 1
        else:
            jobs_df.at[index, "skill_extraction_error"] = str(result.error or "")

        print(
            f"[{relabelled:>3}] {str(row.get('company'))[:16]:16} "
            f"{len(result.skills):>2} skills  "
            f"{result.provider:22} spent ~{spent:,}"
        )

        # Written every time, so stopping costs nothing already paid for.
        jobs_df.to_csv(dataset_path, index=False)

        if delay_seconds > 0:
            time.sleep(delay_seconds)

    if dry_run:
        print(f"Would re-label {planned} postings for about {spent:,} tokens.")
        return

    remaining = sum(1 for _, row in jobs_df.iterrows() if needs_relabelling(row))
    print(f"\nRe-labelled {relabelled} postings for about {spent:,} tokens.")
    print(f"{remaining} still carry a non-Groq label; run again to continue.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Re-label a packaged dataset's skills with Groq, within a budget."
    )
    parser.add_argument("--dataset-path", type=Path, required=True)
    parser.add_argument("--token-budget", type=int, default=DEFAULT_TOKEN_BUDGET)
    parser.add_argument("--delay-seconds", type=float, default=1.0)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be spent without calling the model.",
    )
    arguments = parser.parse_args()

    main(
        dataset_path=arguments.dataset_path,
        token_budget=arguments.token_budget,
        delay_seconds=arguments.delay_seconds,
        dry_run=arguments.dry_run,
    )
