from datetime import UTC, datetime

import pytest

from src.ingestion.canada_jobs import (
    deduplicate_jobs,
    is_posting_active,
    is_target_technical_job,
    prepare_canada_jobs,
    prepare_canada_jobs_with_metrics,
    select_balanced_jobs,
)
from src.processing.job_processor import categorize_role


def test_is_target_technical_job_accepts_target_roles():
    assert is_target_technical_job({"title": "Senior Data Engineer"}) is True
    assert is_target_technical_job({"title": "Backend Software Engineer"}) is True


def test_is_target_technical_job_rejects_non_target_and_management_roles():
    assert is_target_technical_job({"title": "Account Executive"}) is False
    assert is_target_technical_job({"title": "Engineering Manager, Data"}) is False
    assert is_target_technical_job(
        {"title": "Future Opportunities: Software Engineer"}
    ) is False
    assert is_target_technical_job({"title": "VP, AI Platform Engineering"}) is False
    assert is_target_technical_job(
        {"title": "Data Annotation Specialist, Software Engineering"}
    ) is False


def test_is_posting_active_uses_explicit_valid_through_date():
    as_of = datetime(2026, 6, 18, tzinfo=UTC)

    assert is_posting_active({"valid_through": "2026-06-20"}, as_of=as_of) is True
    assert is_posting_active({"valid_through": "2026-06-10"}, as_of=as_of) is False
    assert is_posting_active({"valid_through": ""}, as_of=as_of) is True


def test_prepare_canada_jobs_filters_and_normalizes_postings():
    jobs = [
        {
            "job_id": "1",
            "title": "Data Engineer",
            "company": "Example",
            "location": "Toronto, Ontario, Canada",
            "description": "Build data pipelines with Python and SQL.",
        },
        {
            "job_id": "2",
            "title": "Data Engineer",
            "company": "Example",
            "location": "Seattle, WA",
            "description": "Build data pipelines.",
        },
        {
            "job_id": "3",
            "title": "Account Executive",
            "company": "Example",
            "location": "Toronto, Canada",
            "description": "Sell software.",
        },
    ]

    prepared = prepare_canada_jobs(jobs)

    assert len(prepared) == 1
    assert prepared[0]["location"] == "Toronto, ON"
    assert prepared[0]["province"] == "ON"
    assert prepared[0]["role_category"] == "Data Engineering"


def test_deduplicate_jobs_prefers_stable_job_id():
    jobs = [
        {"job_id": "greenhouse:example:1", "title": "Data Engineer"},
        {"job_id": "greenhouse:example:1", "title": "Updated title"},
    ]

    assert deduplicate_jobs(jobs) == [jobs[0]]


def test_deduplicate_jobs_removes_visible_duplicate_with_different_ids():
    jobs = [
        {
            "job_id": "ashby:example:1",
            "source_url": "https://example.com/jobs/1",
            "company": "Example",
            "title": "Software Engineer",
            "location": "Remote, Canada",
        },
        {
            "job_id": "ashby:example:2",
            "source_url": "https://example.com/jobs/2",
            "company": "Example",
            "title": "Software Engineer",
            "location": "Remote, Canada",
        },
    ]

    assert deduplicate_jobs(jobs) == [jobs[0]]


def test_prepare_canada_jobs_with_metrics_counts_dedup_rejections():
    jobs = [
        {
            "job_id": "greenhouse:example:1",
            "source_url": "https://example.com/jobs/1",
            "title": "Data Engineer",
            "company": "Example",
            "location": "Toronto, Ontario, Canada",
            "description": "Build data pipelines with Python and SQL.",
        },
        {
            "job_id": "greenhouse:example:1",
            "source_url": "https://example.com/jobs/1-copy",
            "title": "Data Engineer",
            "company": "Example",
            "location": "Toronto, Ontario, Canada",
            "description": "Build data pipelines with Python and SQL.",
        },
    ]

    prepared, metrics = prepare_canada_jobs_with_metrics(jobs)

    assert len(prepared) == 1
    assert metrics["dedup_rejected_count"] == 1


def make_software_jobs(*employers: tuple[str, str]) -> list[dict[str, object]]:
    return [
        {
            "job_id": str(index),
            "company": company,
            "location": location,
            "title": "Software Engineer",
            "role_category": "Software Engineering",
            "date_posted": f"2026-06-{28 - index:02d}",
        }
        for index, (company, location) in enumerate(employers)
    ]


def test_select_balanced_jobs_includes_every_role_when_places_are_short():
    jobs = make_software_jobs(*[("A", "Toronto, ON")] * 5)
    jobs.append({**jobs[-1], "job_id": "data", "role_category": "Data Science"})

    selected = select_balanced_jobs(jobs, max_jobs=2)

    assert {job["role_category"] for job in selected} == {
        "Data Science",
        "Software Engineering",
    }


def test_select_balanced_jobs_prefers_new_employers_when_places_are_short():
    jobs = make_software_jobs(
        *[("A", "Toronto, ON")] * 5, ("B", "Toronto, ON"), ("C", "Vancouver, BC")
    )

    selected = select_balanced_jobs(jobs, max_jobs=3)

    assert {job["company"] for job in selected} == {"A", "B", "C"}


def test_select_balanced_jobs_keeps_one_employers_jobs_when_there_is_room():
    jobs = make_software_jobs(*[("A", "Toronto, ON")] * 20)

    assert len(select_balanced_jobs(jobs)) == 20


@pytest.mark.parametrize(
    ("title", "role_category"),
    [
        ("Software Development Engineer - Early Career", "Software Engineering"),
        ("Entry Level Back End Developer", "Software Engineering"),
        ("Platform Full-Stack Engineer New Grad", "Software Engineering"),
        ("Early Career Firmware Engineer", "Software Engineering"),
        ("Salesforce Developer", "Software Engineering"),
        ("Compiler Engineer", "Software Engineering"),
        ("AI Research Engineer New Grad", "AI/ML"),
        ("Data Science Analyst", "Data Science"),
        ("Data Governance Specialist", "Data Engineering"),
        ("Cloud Operations Associate", "Cloud/AWS"),
    ],
)
def test_any_tech_term_in_a_title_keeps_it_and_gives_it_a_role(title, role_category):
    assert is_target_technical_job({"title": title}) is True
    assert categorize_role(title, "") == role_category


@pytest.mark.parametrize(
    "title",
    ["ASIC Verification Engineer", "Quantitative Trader", "Email Coordinator"],
)
def test_titles_without_a_tech_term_are_still_left_out(title):
    assert is_target_technical_job({"title": title}) is False


@pytest.mark.parametrize(
    "title",
    [
        "Payroll & Accounting Specialist (AI First)",
        "Principal Product Designer (AI Experience)",
        "Senior Field Performance Partner, AI",
        "Adoption Specialist - Infrastructure & Agentic",
        "Product Owner, Data Platform & Analytics",
    ],
)
def test_other_professions_are_left_out_despite_a_tech_term(title):
    assert is_target_technical_job({"title": title}) is False


@pytest.mark.parametrize(
    "title",
    ["Software Engineer, Payroll", "Backend Developer, Accounting Platform"],
)
def test_tech_jobs_for_other_departments_are_kept(title):
    assert is_target_technical_job({"title": title}) is True
