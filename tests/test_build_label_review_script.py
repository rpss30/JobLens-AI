import json

from scripts.build_label_review import (
    build_review_page,
    choose_postings,
    list_candidates,
)


def build_example(index: int, **overrides) -> dict[str, object]:
    return {
        "job_id": f"job-{index}",
        "title": "Software Engineer",
        "company": f"Company {index}",
        "description": f"Posting {index} uses Python.",
        "skills": ["python"],
        **overrides,
    }


def test_choose_postings_is_repeatable_and_takes_one_per_company():
    examples = [build_example(index) for index in range(10)]
    # One employer repeating an advert would fill the sample with one opinion.
    examples += [
        build_example(index, company="Company 1") for index in range(10, 30)
    ]

    chosen = choose_postings(examples, count=8)

    assert chosen == choose_postings(list(reversed(examples)), count=8)
    assert len({example["company"] for example in chosen}) == 8


def test_choosing_fewer_postings_keeps_the_same_first_ones():
    examples = [build_example(index) for index in range(10)]

    assert choose_postings(examples, count=3) == (
        choose_postings(examples, count=8)[:3]
    )


def test_list_candidates_merges_both_sources_in_reading_order():
    example = build_example(
        1,
        description="Technical work with Docker, Golang, C and Python.",
        skills=["c", "python", "golang", "teamwork tools"],
    )

    candidates = list_candidates(example)

    # Docker comes from the dictionary alone and Python from both. A label
    # whose words are not in the text goes last.
    assert candidates == ["docker", "golang", "c", "python", "teamwork tools"]


def test_review_page_cannot_be_broken_by_a_posting():
    example = build_example(1, description="</script><b>Python</b>")

    page = build_review_page([example])

    assert "</script><b>" not in page
    data = page.split('id="postings">')[1].split("</script>")[0]
    assert json.loads(data)[0]["description"] == example["description"]
