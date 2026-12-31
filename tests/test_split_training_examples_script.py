from scripts.split_training_examples import (
    add_new_postings,
    drop_near_copies,
    split_by_company,
)


def words(prefix: str, count: int = 100) -> str:
    return " ".join(f"{prefix}{index}" for index in range(count))


def build_example(index: int, company: str, description: str = "") -> dict:
    return {
        "job_id": f"job-{index}",
        "company": company,
        "description": description or words(f"text{index}x"),
    }


def test_near_copies_of_test_postings_and_of_each_other_are_dropped():
    test_text = words("test")
    original = build_example(1, "A")
    examples = [
        original,
        # The same advert for another city.
        build_example(2, "A", original["description"] + " Toronto"),
        build_example(3, "B", "Vancouver " + test_text),
        build_example(4, "C"),
    ]

    kept = drop_near_copies(examples, test_texts=[test_text])

    assert [example["job_id"] for example in kept] == ["job-1", "job-4"]


def test_sharing_some_company_wording_is_not_a_near_copy():
    about_us = words("about", 60)
    examples = [
        build_example(index, "A", f"{about_us} {words(f'role{index}x', 60)}")
        for index in range(2)
    ]

    assert len(drop_near_copies(examples, test_texts=[])) == 2


def test_split_keeps_each_company_on_one_side_and_repeats_exactly():
    examples = [
        build_example(index, f"Company {index % 20}") for index in range(100)
    ]

    training, validation = split_by_company(examples)

    assert len(training) + len(validation) == 100
    assert len(validation) == 15
    assert not {example["company"] for example in training} & {
        example["company"] for example in validation
    }
    assert split_by_company(list(reversed(examples))) == (training, validation)


def test_new_postings_join_training_and_leave_validation_alone():
    """Two training runs can only be compared if both are checked on one set."""
    training = [build_example(1, "A")]
    validation = [build_example(2, "B")]
    examples = [
        *training,
        *validation,
        build_example(3, "C"),
        # Its company is in validation, so learning from it would give hints.
        build_example(4, "B"),
        build_example(5, "D", validation[0]["description"] + " Toronto"),
    ]

    grown = add_new_postings(examples, training, validation, test_texts=[])

    assert [example["job_id"] for example in grown] == ["job-1", "job-3"]
