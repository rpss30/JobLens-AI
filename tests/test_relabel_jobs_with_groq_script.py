import pandas as pd

from scripts import build_canada_jobs_snapshot, relabel_jobs_with_groq
from scripts.build_canada_jobs_snapshot import SnapshotSkillExtractionResult


def dictionary_row(job_id: str, description: str) -> dict[str, object]:
    return {
        "job_id": job_id,
        "title": "Software Engineer New Grad",
        "company": "ExampleCo",
        "description": description,
        "extracted_skills": "['python']",
        "skills_text": "python",
        "skill_extraction_provider": "deterministic_skill_dictionary",
        "skill_extraction_error": "",
        "skill_extraction_model": "deterministic-skill-dictionary",
        "skill_extraction_prompt_version": "deterministic-skill-dictionary-v1",
        "skill_extraction_confidence": 0.5,
    }


def test_relabelling_replaces_the_whole_label_and_never_pays_twice(
    monkeypatch, tmp_path
) -> None:
    """A Groq label has to say it is one in every column, not only some.

    The first run updated the skills and the model but left the dictionary's
    prompt version and confidence beside them. A posting Groq could not label
    keeps its dictionary label whole, and is the only one tried again.
    """
    dataset_path = tmp_path / "jobs.csv"
    pd.DataFrame(
        [dictionary_row("answered", "Python."), dictionary_row("failed", "Python again.")]
    ).to_csv(dataset_path, index=False)
    asked: list[str] = []

    def fake_extract(*, title: str, description: str) -> SnapshotSkillExtractionResult:
        asked.append(description)

        if description == "Python again.":
            return SnapshotSkillExtractionResult(
                skills=["python"],
                provider="deterministic_fallback",
                error="Groq attempt 1: returned no skills",
            )

        return SnapshotSkillExtractionResult(
            skills=["python", "api design"],
            provider="groq",
            model="openai/gpt-oss-120b",
            prompt_version="skill-extraction-v2",
            confidence=0.9,
        )

    monkeypatch.setattr(
        build_canada_jobs_snapshot, "extract_skills_groq_first", fake_extract
    )

    for _ in range(2):
        relabel_jobs_with_groq.main(dataset_path=dataset_path, delay_seconds=0)

    rows = pd.read_csv(dataset_path).set_index("job_id")

    answered = rows.loc["answered"]
    assert answered["skills_text"] == "python, api design"
    assert answered["skill_extraction_provider"] == "groq"
    assert answered["skill_extraction_model"] == "openai/gpt-oss-120b"
    assert answered["skill_extraction_prompt_version"] == "skill-extraction-v2"
    assert answered["skill_extraction_confidence"] == 0.9

    failed = rows.loc["failed"]
    assert failed["skill_extraction_provider"] == "deterministic_skill_dictionary"
    assert failed["skill_extraction_prompt_version"] == "deterministic-skill-dictionary-v1"
    assert failed["skill_extraction_confidence"] == 0.5
    assert "returned no skills" in failed["skill_extraction_error"]

    assert asked == ["Python.", "Python again.", "Python again."]


def test_relabelling_stops_before_the_budget_and_a_dry_run_asks_nothing(
    monkeypatch, tmp_path
) -> None:
    dataset_path = tmp_path / "jobs.csv"
    pd.DataFrame(
        [dictionary_row("first", "a" * 400), dictionary_row("second", "b" * 800)]
    ).to_csv(dataset_path, index=False)
    before = dataset_path.read_text(encoding="utf-8")
    asked: list[str] = []

    def fake_extract(*, title: str, description: str) -> SnapshotSkillExtractionResult:
        asked.append(description)
        return SnapshotSkillExtractionResult(skills=["python"], provider="groq")

    monkeypatch.setattr(
        build_canada_jobs_snapshot, "extract_skills_groq_first", fake_extract
    )
    # Enough for the first posting and one token short of both.
    budget = (
        relabel_jobs_with_groq.estimate_tokens("a" * 400)
        + relabel_jobs_with_groq.estimate_tokens("b" * 800)
        - 1
    )

    relabel_jobs_with_groq.main(
        dataset_path=dataset_path, token_budget=budget, delay_seconds=0, dry_run=True
    )
    assert asked == []
    assert dataset_path.read_text(encoding="utf-8") == before

    relabel_jobs_with_groq.main(
        dataset_path=dataset_path, token_budget=budget, delay_seconds=0
    )
    assert asked == ["a" * 400]
