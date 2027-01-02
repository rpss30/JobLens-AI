"""The prompt and answer format for the fine-tuned skill extractor.

Training and serving both import this. A model learns one exact format, so even
a small wording difference between the two would make its answers worse.
"""

from __future__ import annotations

import json
from typing import Iterable

from src.skill_extraction.schema import DESCRIPTION_CHARACTER_BUDGET


FINE_TUNED_PROMPT_VERSION = "fine-tuned-v1"

# Much shorter than the prompt the teacher gets. The teacher needs every rule
# written out; this model learns the rules from the examples instead.
INSTRUCTION = (
    "List the technical skills this job posting asks for. "
    'Reply with JSON only, like {"skills": ["python", "sql"]}.'
)


def build_fine_tuned_messages(title: str, description: str) -> list[dict[str, str]]:
    """Return the chat messages for one posting, cut where the teacher's was."""
    posting = f"{title}\n\n{description[:DESCRIPTION_CHARACTER_BUDGET]}"

    return [
        {"role": "system", "content": INSTRUCTION},
        {"role": "user", "content": posting},
    ]


def build_fine_tuned_answer(skills: Iterable[str]) -> str:
    """Return the answer to learn, in a form the shared parser accepts."""
    return json.dumps({"skills": list(skills)}, ensure_ascii=False)
