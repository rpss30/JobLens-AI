import json

from scripts.suggest_dictionary_skills import main, suggest_skills
from src.skill_extraction.evaluation import (
    HAND_CHECKED_PATH,
    load_skill_extraction_eval_cases,
)


def build_example(description: str, skills: list[str]) -> dict[str, object]:
    return {"description": description, "skills": skills}


def test_suggest_skills_keeps_common_skills_whose_name_is_reliable():
    examples = [
        build_example(f"Team {index} writes examplelang.", ["examplelang"])
        for index in range(3)
    ]

    suggestions = suggest_skills(examples, dictionary=["python"])

    assert [item.skill for item in suggestions] == ["examplelang"]
    assert suggestions[0].mentioned == 3
    assert suggestions[0].labelled == 3


def test_suggest_skills_leaves_out_rare_ambiguous_and_known_skills():
    examples = [
        build_example(
            f"Team {index} uses Golang and Beacon.", ["golang", "beacon"]
        )
        for index in range(3)
    ]
    # Half the postings use "beacon" as an ordinary word, so matching it
    # would often be wrong.
    examples += [
        build_example(f"Office {index} is a beacon of calm.", [])
        for index in range(3)
    ]
    examples.append(build_example("One team uses rarelang.", ["rarelang"]))

    assert suggest_skills(examples, dictionary=["go"]) == []


def test_suggest_skills_counts_a_repeated_description_once():
    examples = [
        build_example("The same advert, written in examplelang.", ["examplelang"])
        for _ in range(3)
    ]

    assert suggest_skills(examples, dictionary=[]) == []


def test_suggestions_never_come_from_the_hand_checked_postings(tmp_path, capsys):
    cases = load_skill_extraction_eval_cases(HAND_CHECKED_PATH)[:3]
    examples = [
        {
            "job_id": case.id,
            **build_example(case.description, ["examplelang"]),
        }
        for case in cases
    ]
    path = tmp_path / "examples.jsonl"
    path.write_text("".join(json.dumps(example) + "\n" for example in examples))

    main(examples_path=path, minimum_postings=1, minimum_agreement=0)

    assert "from 0 labelled postings" in capsys.readouterr().out
