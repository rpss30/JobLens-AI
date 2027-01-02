"""Ask the fine-tuned model, served by llama.cpp, for a posting's skills."""

from __future__ import annotations

import requests

from src.skill_extraction.fine_tuned_prompt import build_fine_tuned_messages
from src.skill_extraction.normalizer import SKILL_ALIASES, normalize_skill_text
from src.skill_extraction.schema import parse_skill_extraction_json


# The name saved with each label. Change it with the model, so postings read by
# an older one are read again.
FINE_TUNED_MODEL = "joblens-skill-extractor-1.5b-q4"
MAX_ANSWER_TOKENS = 400
TIMEOUT_SECONDS = 180


class FineTunedExtractionError(RuntimeError):
    """The model could not be reached, or its answer could not be read."""


def is_named_in(skill: str, text: str) -> bool:
    """Say whether the text has this skill, or a short form of it such as k8s."""
    names = [skill, *(short for short, full in SKILL_ALIASES.items() if full == skill)]
    padded_text = f" {normalize_skill_text(text)} "

    return any(f" {normalize_skill_text(name)} " in padded_text for name in names)


def extract_skills_with_fine_tuned_model(
    title: str,
    description: str,
    *,
    server_url: str,
) -> list[str]:
    """Return the skills the model lists, using the settings it was scored with.

    The model sometimes invents skills, so any the posting never names are
    dropped. On the validation postings Groq agreed with 168 of the 184 that
    were named, but only 3 of the 10 that were not.
    """
    try:
        response = requests.post(
            f"{server_url}/v1/chat/completions",
            json={
                "messages": build_fine_tuned_messages(title, description),
                "temperature": 0,
                "max_tokens": MAX_ANSWER_TOKENS,
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        answer = response.json()["choices"][0]["message"]["content"]
        skills = parse_skill_extraction_json(answer).skills
    except (requests.RequestException, ValueError, LookupError, TypeError) as error:
        raise FineTunedExtractionError(str(error)) from error

    posting = f"{title} {description}"
    return [skill for skill in skills if is_named_in(skill, posting)]
