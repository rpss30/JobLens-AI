from types import SimpleNamespace

import pandas as pd
import pytest

from scripts import build_canada_jobs_snapshot, relabel_jobs_with_groq

DAILY_LIMIT_MESSAGE = (
    "Error code: 429 - {'error': {'message': 'Rate limit reached for model "
    "`openai/gpt-oss-120b` on requests per day (RPD): Limit 100, Used 100, "
    "Requested 1. Please try again in 14m24s.', 'code': 'rate_limit_exceeded'}}"
)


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


def groq_answer(*skills: str) -> SimpleNamespace:
    return SimpleNamespace(
        skills=list(skills),
        skill_items=[SimpleNamespace(confidence=0.9) for _ in skills],
        model="openai/gpt-oss-120b",
        prompt_version="skill-extraction-v2",
    )


@pytest.fixture
def groq(monkeypatch) -> SimpleNamespace:
    """Stand in for the network call only, so the real retry rules still run."""
    fake = SimpleNamespace(asked=[], answers={}, models=set())

    def fake_extract(
        *, title: str, description: str, model: str | None = None
    ) -> SimpleNamespace:
        fake.asked.append(description)
        fake.models.add(model)
        answer = fake.answers.get(description, groq_answer("python", "api design"))

        if isinstance(answer, Exception):
            raise answer

        return answer

    monkeypatch.setattr(
        build_canada_jobs_snapshot, "extract_skills_with_groq", fake_extract
    )
    monkeypatch.setattr(build_canada_jobs_snapshot.time, "sleep", lambda seconds: None)
    return fake


def test_relabelling_replaces_the_whole_label_and_never_pays_twice(
    groq, tmp_path
) -> None:
    """A Groq label has to say it is one in every column, not only some.

    A posting Groq could not label keeps its dictionary label whole. One Groq
    read and found nothing in is asked about once, since the same question
    gets the same answer. One that failed before it was read is tried again.
    """
    dataset_path = tmp_path / "jobs.csv"
    pd.DataFrame(
        [
            dictionary_row("answered", "Python."),
            dictionary_row("empty", "Our values."),
            dictionary_row("failed", "Python again."),
        ]
    ).to_csv(dataset_path, index=False)
    groq.answers = {
        "Our values.": groq_answer(),
        "Python again.": RuntimeError("Connection error."),
    }

    for _ in range(2):
        relabel_jobs_with_groq.main(dataset_path=dataset_path, delay_seconds=0)

    rows = pd.read_csv(dataset_path).set_index("job_id")

    answered = rows.loc["answered"]
    assert answered["skills_text"] == "python, api design"
    assert answered["skill_extraction_provider"] == "groq"
    assert answered["skill_extraction_model"] == "openai/gpt-oss-120b"
    assert answered["skill_extraction_prompt_version"] == "skill-extraction-v2"
    assert answered["skill_extraction_confidence"] == 0.9

    for job_id, reason in (
        ("empty", "returned no skills"),
        ("failed", "Connection error."),
    ):
        kept = rows.loc[job_id]
        assert kept["skills_text"] == "python"
        assert kept["skill_extraction_provider"] == "deterministic_skill_dictionary"
        assert (
            kept["skill_extraction_prompt_version"]
            == "deterministic-skill-dictionary-v1"
        )
        assert kept["skill_extraction_confidence"] == 0.5
        assert reason in kept["skill_extraction_error"]

    assert groq.asked == ["Python.", "Our values.", "Python again.", "Python again."]
    # Named on every call, so neither .env nor a fallback can swap the teacher.
    assert groq.models == {"openai/gpt-oss-120b"}


def test_relabelling_stops_before_the_budget_and_a_dry_run_asks_nothing(
    groq, tmp_path, capsys
) -> None:
    dataset_path = tmp_path / "jobs.csv"
    pd.DataFrame(
        [dictionary_row("first", "a" * 400), dictionary_row("second", "b" * 800)]
    ).to_csv(dataset_path, index=False)
    before = dataset_path.read_text(encoding="utf-8")
    # Enough for the first posting and one token short of both.
    tokens = (
        relabel_jobs_with_groq.estimate_tokens("a" * 400)
        + relabel_jobs_with_groq.estimate_tokens("b" * 800)
        - 1
    )

    for budget in ({"token_budget": tokens}, {"request_budget": 1}):
        dataset_path.write_text(before, encoding="utf-8")
        groq.asked.clear()

        relabel_jobs_with_groq.main(
            dataset_path=dataset_path, delay_seconds=0, dry_run=True, **budget
        )
        assert "Would re-label 1 postings" in capsys.readouterr().out
        assert groq.asked == []
        assert dataset_path.read_text(encoding="utf-8") == before

        relabel_jobs_with_groq.main(
            dataset_path=dataset_path, delay_seconds=0, **budget
        )
        assert groq.asked == ["a" * 400]


@pytest.mark.parametrize(
    "refusal",
    [
        DAILY_LIMIT_MESSAGE,
        "No configured Groq model is available. Tried: openai/gpt-oss-120b.",
    ],
    ids=["daily limit", "model retired"],
)
def test_relabelling_stops_when_groq_refuses_without_blaming_the_posting(
    groq, tmp_path, refusal
) -> None:
    """Every later request would be refused too, and none was ever read."""
    dataset_path = tmp_path / "jobs.csv"
    pd.DataFrame(
        [
            dictionary_row("first", "a" * 400),
            dictionary_row("refused", "b" * 800),
            dictionary_row("never asked", "c" * 1200),
        ]
    ).to_csv(dataset_path, index=False)
    groq.answers = {"b" * 800: RuntimeError(refusal)}

    relabel_jobs_with_groq.main(dataset_path=dataset_path, delay_seconds=0)

    assert "c" * 1200 not in groq.asked
    rows = pd.read_csv(dataset_path).set_index("job_id")
    assert rows.loc["first", "skill_extraction_provider"] == "groq"
    assert rows["skill_extraction_error"].isna().all()
