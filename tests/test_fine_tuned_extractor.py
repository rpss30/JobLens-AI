import pytest
import requests

from src.skill_extraction import fine_tuned_extractor
from src.skill_extraction.fine_tuned_prompt import build_fine_tuned_messages


def answer_with(monkeypatch, content: str, status_code: int = 200) -> list[dict]:
    sent = []

    def post(url, *, json, timeout):
        sent.append({"url": url, **json})
        response = requests.Response()
        response.status_code = status_code
        response.json = lambda: {"choices": [{"message": {"content": content}}]}
        return response

    monkeypatch.setattr(fine_tuned_extractor.requests, "post", post)
    return sent


def test_model_is_asked_exactly_as_it_was_trained(monkeypatch) -> None:
    sent = answer_with(monkeypatch, '{"skills": ["Python", "golang"]}')

    skills = fine_tuned_extractor.extract_skills_with_fine_tuned_model(
        "Engineer", "Write Python and Go.", server_url="http://127.0.0.1:8080"
    )

    assert skills == ["python", "Go"]
    assert sent[0]["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert sent[0]["messages"] == build_fine_tuned_messages(
        "Engineer", "Write Python and Go."
    )
    assert sent[0]["temperature"] == 0


@pytest.mark.parametrize(
    ("content", "status_code"), [("not json", 200), ("{}", 200), ("", 500)]
)
def test_a_bad_answer_raises_an_error_the_caller_can_catch(
    monkeypatch, content, status_code
) -> None:
    answer_with(monkeypatch, content, status_code)

    with pytest.raises(fine_tuned_extractor.FineTunedExtractionError):
        fine_tuned_extractor.extract_skills_with_fine_tuned_model(
            "Engineer", "Write Python.", server_url="http://127.0.0.1:8080"
        )


def test_skills_the_posting_never_names_are_dropped(monkeypatch) -> None:
    answer_with(monkeypatch, '{"skills": ["java", "kubernetes", "docker", "c++"]}')

    skills = fine_tuned_extractor.extract_skills_with_fine_tuned_model(
        "Docker Engineer",
        "Write JavaScript and run it on k8s.",
        server_url="http://127.0.0.1:8080",
    )

    assert skills == ["kubernetes", "docker"]
