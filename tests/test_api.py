from fastapi.testclient import TestClient
from src.api.main import app
from datetime import UTC, datetime
from pathlib import Path
import subprocess
import sys

import pandas as pd

from src.api.services import (
    analysis_run_service,
    analysis_service,
    dataset_service,
    job_listing_service,
    market_insights_service,
    report_service,
    saved_job_service,
)
from src.api.schemas import AnalyzeRequest

client = TestClient(app)

ROOT_DIR = Path(__file__).resolve().parents[1]


def test_health_check_returns_ok() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_analyze_returns_candidate_fit_summary() -> None:
    response = client.post(
        "/analyze",
        json={
            "current_skills": ["Python", "SQL", "Pandas"],
            "target_roles": ["Data Scientist"],
            "location": "Any",
            "experience_level": "Entry Level",
            "candidate_experience": "3-5 years",
            "top_skills": 5,
            "top_jobs": 6,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "local_sample"
    assert data["jobs_analyzed"] > 0
    assert data["best_role"]
    assert data["weighted_match_score"] >= 0
    assert data["top_missing_skill"]

    assert "recommended_skills" in data
    assert "role_scores" in data
    assert "top_matching_jobs" in data
    assert data["resume_analysis"] is None

    assert len(data["recommended_skills"]) <= 5
    assert len(data["top_matching_jobs"]) <= 6

    first_role_score = data["role_scores"][0]

    assert "role_category" in first_role_score
    assert "weighted_match_score" in first_role_score
    assert "matched_skills" in first_role_score
    assert "related_skills" in first_role_score
    assert "missing_skills" in first_role_score
    assert "representative_job_count" in first_role_score
    assert "sample_confidence" in first_role_score
    assert "headline_eligible" in first_role_score

    first_job_match = data["top_matching_jobs"][0]

    assert "related_skills_count" in first_job_match
    assert "related_skills_preview" in first_job_match
    assert "search_relevance" in first_job_match
    assert "source" in first_job_match
    assert "source_url" in first_job_match
    assert first_job_match["skill_match_score"] == first_job_match["job_match_score"]
    assert first_job_match["candidate_experience"] == "3-5 years"
    assert "required_experience" in first_job_match
    assert "required_experience_years" in first_job_match
    assert "experience_fit" in first_job_match
    assert "matched_required_skills" in first_job_match
    assert "missing_required_skills" in first_job_match
    assert "matched_preferred_skills" in first_job_match
    assert "missing_preferred_skills" in first_job_match
    assert "preferred_skill_coverage" in first_job_match

    # A match is saved and sorted by date the same way a browsed posting is,
    # so it has to arrive carrying both.
    assert first_job_match["job_id"]
    assert "date_posted" in first_job_match

    # Every skill the posting asks for, split by whether the candidate has it.
    posting_skills = (
        first_job_match["matched_skills"] + first_job_match["missing_skills"]
    )

    assert posting_skills
    assert len(set(posting_skills)) == len(posting_skills)
    assert len(first_job_match["matched_skills"]) == (
        first_job_match["matched_skills_count"]
    )
    assert len(first_job_match["missing_skills"]) == (
        first_job_match["missing_skills_count"]
    )

    by_role = data["recommended_skills_by_role"]

    # The headline gap is the one the skills chart puts first for the same
    # role, rather than the strongest gap across every posting: the two sit on
    # one screen and must not name different skills.
    best_role_gaps = next(
        (
            entry["skills"]
            for entry in data["recommended_skills_by_role"]
            if entry["role_category"] == data["best_role"]
        ),
        [],
    )

    if best_role_gaps:
        assert data["top_missing_skill"] == best_role_gaps[0]["skill"]

    assert by_role
    assert {entry["role_category"] for entry in by_role} <= {
        score["role_category"] for score in data["role_scores"]
    }
    assert all(len(entry["skills"]) <= 5 for entry in by_role)
    assert all(entry["job_count"] > 0 for entry in by_role)
    # Ranked like the role fit bars, so the tabs read in the same order.
    assert [entry["role_category"] for entry in by_role] == sorted(
        (entry["role_category"] for entry in by_role),
        key=lambda role: next(
            score["weighted_match_score"]
            for score in data["role_scores"]
            if score["role_category"] == role
        ),
        reverse=True,
    )


def test_analyze_accepts_legacy_top_n_for_result_limits() -> None:
    response = client.post(
        "/analyze",
        json={
            "current_skills": ["Python", "SQL", "Pandas"],
            "target_roles": ["Data Scientist"],
            "location": "Any",
            "experience_level": "Entry Level",
            "top_n": 1,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data["recommended_skills"]) <= 1
    assert len(data["top_matching_jobs"]) <= 1


def test_filter_options_expose_canada_snapshot_selections() -> None:
    response = client.get(
        "/filter-options",
        params={"dataset_name": "canada_snapshot"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "canada_snapshot"
    assert data["target_roles"]
    assert data["role_categories"]
    assert data["skills"]
    assert data["locations"]

    # Derived from the dataset so filters always match stored values.
    assert "Senior" in data["experience_levels"]

    assert data["summary"]["job_count"] > 0
    assert data["summary"]["company_count"] > 0


def test_filter_options_expose_early_career_global_selections() -> None:
    response = client.get(
        "/filter-options",
        params={"dataset_name": "early_career_global"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "early_career_global"
    assert data["target_roles"]
    assert data["role_categories"]
    assert data["skills"]
    assert data["locations"]
    assert data["experience_levels"] == ["Entry Level"]
    assert data["summary"]["job_count"] > 0
    assert data["summary"]["company_count"] > 0


def test_filter_options_return_404_for_unavailable_local_dataset(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_service,
        "load_canada_snapshot_jobs",
        lambda: pd.DataFrame(),
    )
    monkeypatch.setitem(
        analysis_service.LOCAL_DATASET_LOADERS,
        analysis_service.CANADA_SNAPSHOT_DATASET_NAME,
        analysis_service.load_canada_snapshot_jobs,
    )

    response = client.get(
        "/filter-options",
        params={"dataset_name": "canada_snapshot"},
    )

    assert response.status_code == 404
    assert "canada_snapshot" in response.json()["detail"]


def test_candidate_report_downloads_markdown_and_pdf() -> None:
    request_body = {
        "current_skills": ["Python", "SQL", "Docker"],
        "search_query": "backend engineer",
        "dataset_name": "canada_snapshot",
        "top_n": 5,
    }

    markdown_response = client.post(
        "/reports/candidate",
        params={"format": "markdown"},
        json=request_body,
    )

    assert markdown_response.status_code == 200
    assert markdown_response.headers["content-type"].startswith("text/markdown")
    assert ".md" in markdown_response.headers["content-disposition"]
    assert "JobLens AI Candidate Skill-Gap Report" in markdown_response.text

    analyze_response = client.post("/analyze", json=request_body)

    assert analyze_response.status_code == 200
    assert (
        f"- Top recommended skill gap: {analyze_response.json()['top_missing_skill']}"
        in markdown_response.text
    )

    pdf_response = client.post(
        "/reports/candidate",
        params={"format": "pdf"},
        json=request_body,
    )

    assert pdf_response.status_code == 200
    assert pdf_response.headers["content-type"] == "application/pdf"
    assert pdf_response.content.startswith(b"%PDF-")

    unsupported_response = client.post(
        "/reports/candidate",
        params={"format": "docx"},
        json=request_body,
    )

    assert unsupported_response.status_code == 422


def test_candidate_report_uses_role_specific_top_gap(monkeypatch) -> None:
    frames = analysis_service.AnalysisFrames(
        dataset_name="test_dataset",
        filtered_jobs=pd.DataFrame([{"title": "Backend Engineer"}]),
        analysis_skills=["Python"],
        role_scores_df=pd.DataFrame(
            [
                {
                    "role_category": "Software Engineering",
                    "weighted_match_score": 72.0,
                    "missing_skills": ["role-row gap"],
                    "representative_job_count": 3,
                    "sample_confidence": "Moderate",
                    "headline_eligible": True,
                }
            ]
        ),
        recommended_skills_df=pd.DataFrame([{"skill": "flat-list gap"}]),
        recommended_skills_by_role={
            "Software Engineering": pd.DataFrame(
                [{"skill": "per-role ranked gap"}]
            ),
        },
        resume_analysis=None,
    )
    captured_arguments = {}

    def fake_compute_analysis_frames(request: AnalyzeRequest):
        return frames

    def fake_candidate_report_markdown(**kwargs) -> str:
        captured_arguments.update(kwargs)
        return f"gap={kwargs['top_missing_skill_override']}"

    monkeypatch.setattr(
        report_service,
        "compute_analysis_frames",
        fake_compute_analysis_frames,
    )
    monkeypatch.setattr(
        report_service,
        "get_job_match_details",
        lambda **kwargs: pd.DataFrame(),
    )
    monkeypatch.setattr(
        report_service,
        "get_candidate_fit_summary",
        lambda **kwargs: {},
    )
    monkeypatch.setattr(
        report_service,
        "generate_candidate_report_markdown",
        fake_candidate_report_markdown,
    )

    content, _, _ = report_service.generate_candidate_report(
        AnalyzeRequest(current_skills=["Python"]),
        "markdown",
    )

    assert content.decode("utf-8") == "gap=per-role ranked gap"
    assert (
        captured_arguments["top_missing_skill_override"]
        == "per-role ranked gap"
    )


def test_jobs_support_search_sorting_and_pagination() -> None:
    response = client.get(
        "/jobs",
        params={"dataset_name": "canada_snapshot", "limit": 3},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "canada_snapshot"
    assert data["total"] > 3
    assert len(data["jobs"]) == 3
    assert data["jobs"][0]["title"]
    assert data["jobs"][0]["source_url"]

    search_response = client.get(
        "/jobs",
        params={
            "dataset_name": "canada_snapshot",
            "search_query": "machine learning platform",
            "limit": 3,
        },
    )

    search_data = search_response.json()

    # A free-text query narrows the slice and ranks by relevance.
    assert search_data["total"] < data["total"]
    assert search_data["jobs"][0]["search_relevance"] > 0

    sorted_response = client.get(
        "/jobs",
        params={
            "dataset_name": "canada_snapshot",
            "sort_by": "company",
            "sort_order": "asc",
            "limit": 5,
        },
    )

    companies = [job["company"] for job in sorted_response.json()["jobs"]]

    assert companies == sorted(companies)

    assert client.get("/jobs", params={"sort_by": "unsupported"}).status_code == 422

    # Role category is matched whole, like the employer filter beside it: the
    # categories are a fixed set the extractor assigns, not words to search for.
    first = sorted_response.json()["jobs"][0]

    narrowed = client.get(
        "/jobs",
        params={
            "dataset_name": "canada_snapshot",
            "role_category": first["role_category"],
            "limit": 50,
        },
    )

    assert narrowed.status_code == 200

    categories = {job["role_category"] for job in narrowed.json()["jobs"]}

    assert categories == {first["role_category"]}
    assert narrowed.json()["total"] < data["total"]


def test_jobs_browse_early_career_global_dataset() -> None:
    response = client.get(
        "/jobs",
        params={"dataset_name": "early_career_global", "limit": 5},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "early_career_global"
    assert data["total"] > len(data["jobs"])
    assert len(data["jobs"]) == 5
    assert {job["experience_level"] for job in data["jobs"]} == {"Entry Level"}
    assert {job["source"] for job in data["jobs"]} == {"simplify_new_grad"}


def test_market_insights_summarize_demand_without_a_candidate_profile() -> None:
    response = client.post(
        "/market-insights",
        json={"dataset_name": "canada_snapshot", "top_n": 5},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "canada_snapshot"
    assert data["jobs_analyzed"] > 0
    assert 0 < len(data["skill_demand"]) <= 5
    assert data["skill_demand"][0]["job_count"] > 0
    assert data["role_skill_importance"]
    # Skills are ranked per role. Taking the top rows across all roles at once
    # let the busiest category crowd smaller ones out entirely.
    roles_with_skills = {
        row["role_category"] for row in data["role_skill_importance"]
    }
    # role_distribution is capped by top_n, so this is a subset check: the
    # point is that no listed role comes back with nothing.
    assert {
        row["role_category"] for row in data["role_distribution"]
    } <= roles_with_skills

    first_skill = data["role_skill_importance"][0]

    assert first_skill["demand_signal"] in {"leading", "common", "specialized"}
    assert first_skill["requirement_signal"] in {
        "required",
        "preferred",
        "mixed",
        "unclear",
    }
    # The counts behind the labels travel with them, so the page can show its
    # evidence rather than asking anyone to trust a hidden weighting.
    assert first_skill["role_job_count"] >= first_skill["job_count"] > 0

    assert data["jobs_by_location"]
    # Locations rank places only. "Hybrid" used to outrank every real city.
    assert all(row["location"] for row in data["jobs_by_location"])
    assert not {row["location"] for row in data["jobs_by_location"]} & {
        "Hybrid",
        "Remote",
        "On-site",
    }

    # Every posting lands in exactly one workplace type, including the ones
    # that never say which, so the rollup accounts for the whole slice.
    assert {row["workplace_type"] for row in data["workplace_types"]} <= {
        "Remote",
        "Hybrid",
        "On-site",
        "Not stated",
    }
    assert (
        sum(row["job_count"] for row in data["workplace_types"])
        == data["jobs_analyzed"]
    )
    assert data["postings_without_location"] >= 0

    assert data["top_companies"]

    # Each employer carries what its card shows, so the page does not have to
    # go back to the dataset for any of it.
    leading_employer = data["top_companies"][0]

    assert leading_employer["job_count"] > 0
    assert leading_employer["role_categories"]
    assert leading_employer["top_skills"]
    assert leading_employer["location"]
    assert leading_employer["workplace_type"] in {
        "Remote",
        "Hybrid",
        "On-site",
        "Not stated",
    }
    # A guess at the employer's own site, never the job board it advertises on.
    assert "greenhouse.io" not in leading_employer["domain"]
    assert "ashbyhq.com" not in leading_employer["domain"]

    assert data["role_distribution"]

    no_match_response = client.post(
        "/market-insights",
        json={
            "dataset_name": "canada_snapshot",
            "search_query": "underwater basket weaving",
            "location": "Antarctica",
        },
    )

    assert no_match_response.status_code == 404


def test_market_insights_are_worked_out_once_for_bundled_datasets(monkeypatch) -> None:
    """
    Every Market Insights view asks for these, and working them out takes
    seconds on the production server. A bundled dataset cannot change while
    the API runs. A database one can, so its answer is never kept.
    """
    jobs_df = analysis_service.load_api_jobs()
    loads: list[str] = []

    def count_load(dataset_name):
        loads.append(dataset_name)
        return dataset_name, jobs_df

    monkeypatch.setattr(market_insights_service, "load_jobs_for_analysis", count_load)
    market_insights_service.bundled_market_insights.cache_clear()

    def ask(dataset_name: str, top_n: int) -> dict:
        response = client.post(
            "/market-insights", json={"dataset_name": dataset_name, "top_n": top_n}
        )
        assert response.status_code == 200
        return response.json()

    try:
        assert ask("local_sample", 3) == ask("local_sample", 3)
        assert loads == ["local_sample"]

        # A different question is not answered from the first one's result.
        assert len(ask("local_sample", 1)["skill_demand"]) == 1
        assert loads == ["local_sample", "local_sample"]

        ask("from_database", 3)
        ask("from_database", 3)
        assert loads[2:] == ["from_database", "from_database"]
    finally:
        market_insights_service.bundled_market_insights.cache_clear()


def test_analyze_supports_free_text_search_without_target_roles() -> None:
    response = client.post(
        "/analyze",
        json={
            "current_skills": ["Python", "SQL", "Pandas"],
            "target_roles": [],
            "search_query": "data scientist",
            "location": "Any",
            "experience_level": "Any",
            "top_skills": 5,
            "top_jobs": 5,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["jobs_analyzed"] > 0
    assert data["top_matching_jobs"]
    assert data["top_matching_jobs"][0]["search_relevance"] > 0


def test_analyze_supports_semantic_search_mode() -> None:
    response = client.post(
        "/analyze",
        json={
            "current_skills": ["Python", "PostgreSQL", "Docker"],
            "target_roles": [],
            "search_query": "server-side database APIs",
            "search_mode": "semantic",
            "location": "Any",
            "experience_level": "Any",
            "top_skills": 5,
            "top_jobs": 5,
        },
    )

    assert response.status_code == 200

    data = response.json()
    first_job_match = data["top_matching_jobs"][0]

    assert first_job_match["search_mode"] == "semantic"
    assert first_job_match["semantic_relevance"] > 0
    assert first_job_match["search_relevance"] == first_job_match[
        "semantic_relevance"
    ]


def test_resume_skills_extracts_without_running_an_analysis() -> None:
    """The analyze form needs the skills before the whole request is ready."""
    resume_text = """
    Built FastAPI REST APIs with Python, PostgreSQL, Docker, and AWS,
    plus SQL-backed analytics dashboards.
    """

    response = client.post("/resume/skills", json={"resume_text": resume_text})

    assert response.status_code == 200

    skills = response.json()["skills"]

    assert "python" in skills
    assert "postgresql" in skills
    # The pasted text is never echoed back to the caller.
    assert resume_text.strip() not in str(response.json())


def test_resume_skills_reads_dataset_skills_beyond_the_curated_list(
    monkeypatch,
) -> None:
    """The curated taxonomy covered barely half of what jobs actually ask for.

    Naming a dataset adds the skills its postings list, so the resume box and
    the skills list on the analyze form recognise the same vocabulary.
    """
    # The dataset is staged because a refresh where Groq was unavailable holds
    # only curated skills, which would fail here on data, not behaviour.
    jobs = pd.DataFrame({"extracted_skills": [["python", "examplelang"]]})
    monkeypatch.setattr(
        "src.api.routers.resume.load_jobs_for_analysis",
        lambda dataset_name: (dataset_name, jobs),
    )
    resume_text = "Built production systems with examplelang."

    curated = client.post("/resume/skills", json={"resume_text": resume_text})
    with_dataset = client.post(
        "/resume/skills",
        json={"resume_text": resume_text, "dataset_name": "canada_snapshot"},
    )

    assert curated.status_code == 200
    assert with_dataset.status_code == 200
    assert "examplelang" not in curated.json()["skills"]
    assert "examplelang" in with_dataset.json()["skills"]


def test_resume_skills_ignores_words_too_generic_to_infer() -> None:
    """A heading or a profile URL is not a claim to a skill."""
    response = client.post(
        "/resume/skills",
        json={
            "resume_text": "I work with data in the cloud and push to github.",
            "dataset_name": "canada_snapshot",
        },
    )

    assert response.status_code == 200
    assert response.json()["skills"] == []


def test_resume_skills_returns_nothing_for_empty_text() -> None:
    response = client.post("/resume/skills", json={"resume_text": "   "})

    assert response.status_code == 200
    assert response.json()["skills"] == []


def test_analyze_supports_resume_text_without_manual_skills_or_search_scope() -> None:
    resume_text = """
    Built FastAPI REST APIs with Python, PostgreSQL, Docker, AWS, CI/CD,
    monitoring dashboards, and SQL-backed analytics projects.
    """

    response = client.post(
        "/analyze",
        json={
            "current_skills": [],
            "resume_text": resume_text,
            "target_roles": [],
            "search_query": "",
            "location": "Any",
            "experience_level": "Any",
            "top_skills": 5,
            "top_jobs": 5,
        },
    )

    assert response.status_code == 200

    data = response.json()
    resume_analysis = data["resume_analysis"]
    serialized_response = str(data)

    assert resume_analysis["provided"] is True
    assert "not persisted" in resume_analysis["privacy_note"]
    assert resume_text.strip() not in serialized_response
    assert "python" in resume_analysis["combined_skills"]
    assert "postgresql" in resume_analysis["combined_skills"]
    assert resume_analysis["fit_score"] >= 0
    assert resume_analysis["learning_priorities"]
    assert resume_analysis["suggested_resume_keywords"]
    assert resume_analysis["top_matching_jobs"]
    assert resume_analysis["top_matching_jobs"][0]["explanation"]


def test_analyze_returns_404_when_no_jobs_match() -> None:
    response = client.post(
        "/analyze",
        json={
            "current_skills": ["Python"],
            "target_roles": ["Quantum Banana Engineer"],
            "location": "Nowhere",
            "experience_level": "Senior Level",
        },
    )

    assert response.status_code == 404
    assert "No jobs match the filters" in response.json()["detail"]


def test_analyze_validates_required_skills_and_roles() -> None:
    response = client.post(
        "/analyze",
        json={
            "current_skills": [],
            "target_roles": [],
            "location": "Any",
            "experience_level": "Any",
        },
    )

    assert response.status_code == 422


def test_analyze_accepts_skills_without_a_search_query_or_target_role() -> None:
    """Skills alone are enough scope: the analyze form asks for nothing else."""
    response = client.post(
        "/analyze",
        json={
            "current_skills": ["Python"],
            "target_roles": [],
            "search_query": " ",
            "location": "Any",
            "experience_level": "Any",
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["jobs_analyzed"] > 0
    # Every match carries the category the results view filters on.
    assert all(job["role_category"] for job in data["top_matching_jobs"])

def make_api_processed_jobs_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "job_id": None,
                "title": "Data Scientist",
                "company": "TestCo",
                "location": "Toronto ON",
                "description": "Analyze data using Python, SQL, Pandas, and statistics.",
                "experience_level": "Entry Level",
                "clean_title": "data scientist",
                "clean_description": "analyze data using python sql pandas and statistics",
                "extracted_skills": ["Python", "SQL", "Pandas", "statistics"],
                "role_category": "Data Science",
                "skills_text": "Python, SQL, Pandas, statistics",
            }
        ]
    )

def make_zero_overlap_api_processed_jobs_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "job_id": None,
                "title": "Backend Software Engineer",
                "company": "TestCo",
                "location": "Remote",
                "description": "Build backend services using Go and Java.",
                "experience_level": "Senior",
                "clean_title": "backend software engineer",
                "clean_description": "build backend services using go and java",
                "extracted_skills": ["Go", "Java", "SQL"],
                "role_category": "Software Engineering",
                "skills_text": "Go, Java, SQL",
            }
        ]
    )

def make_saved_analysis_run() -> dict:
    return {
        "id": 1,
        "name": "analysis_20260101_data_science_sample_jobs",
        "dataset_name": "sample_jobs",
        "target_roles": ["Data Scientist"],
        "location": "Any",
        "experience_level": "Entry Level",
        "candidate_experience": "3-5 years",
        "current_skills": ["Python", "SQL", "Pandas"],
        "best_role": "Data Science",
        "weighted_match_score": 75.5,
        "top_missing_skill": "spark",
        "jobs_analyzed": 20,
        "recommended_skills": ["spark", "statistics"],
        "role_scores": [
            {
                "role_category": "Data Science",
                "weighted_match_score": 75.5,
            }
        ],
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
    }

def test_list_datasets_returns_database_datasets(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        dataset_service.database_repository,
        "list_datasets",
        lambda: [
            {
                "name": "sample_jobs",
                "source_type": "sample_csv",
                "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            }
        ],
    )

    response = client.get("/datasets")

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1
    assert data[0]["name"] == "sample_jobs"
    assert data[0]["source_type"] == "sample_csv"
    assert "created_at" in data[0]


def test_list_datasets_supports_filter_sort_and_pagination(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        dataset_service.database_repository,
        "list_datasets",
        lambda: [
            {
                "name": "sample_jobs",
                "source_type": "sample_csv",
                "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            },
            {
                "name": "zeta_upload",
                "source_type": "uploaded_csv",
                "created_at": datetime(2026, 1, 3, tzinfo=UTC),
            },
            {
                "name": "alpha_upload",
                "source_type": "uploaded_csv",
                "created_at": datetime(2026, 1, 2, tzinfo=UTC),
            },
        ],
    )

    response = client.get(
        "/datasets",
        params={
            "source_type": "uploaded_csv",
            "sort_by": "name",
            "sort_order": "asc",
            "limit": 1,
            "offset": 1,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1
    assert data[0]["name"] == "zeta_upload"


def test_list_datasets_validates_query_parameters() -> None:
    response = client.get(
        "/datasets",
        params={
            "sort_by": "unsupported_field",
            "limit": 0,
        },
    )

    assert response.status_code == 422


def test_list_datasets_returns_503_when_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: False,
    )

    response = client.get("/datasets")

    assert response.status_code == 503
    assert "PostgreSQL is unavailable" in response.json()["detail"]


def test_analyze_can_use_database_dataset(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_service.database_repository,
        "load_processed_jobs_dataframe",
        lambda dataset_name: make_api_processed_jobs_df(),
    )

    response = client.post(
        "/analyze",
        json={
            "dataset_name": "sample_jobs",
            "current_skills": ["Python", "SQL", "Pandas"],
            "target_roles": ["Data Scientist"],
            "location": "Any",
            "experience_level": "Entry Level",
            "top_skills": 5,
            "top_jobs": 5,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "sample_jobs"
    assert data["jobs_analyzed"] == 1
    assert data["best_role"] == "Data Science"
    assert data["top_matching_jobs"][0]["title"] == "Data Scientist"


def test_analyze_omits_zero_score_top_matching_jobs(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_service.database_repository,
        "load_processed_jobs_dataframe",
        lambda dataset_name: make_zero_overlap_api_processed_jobs_df(),
    )

    response = client.post(
        "/analyze",
        json={
            "dataset_name": "sample_jobs",
            "current_skills": ["Python", "Docker"],
            "target_roles": ["Backend Software Engineer"],
            "location": "Any",
            "experience_level": "Any",
            "top_skills": 5,
            "top_jobs": 5,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["best_role"] == "No skill overlap"
    assert data["weighted_match_score"] == 0.0
    assert data["top_matching_jobs"] == []


def test_analyze_database_dataset_returns_404_when_dataset_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_service.database_repository,
        "load_processed_jobs_dataframe",
        lambda dataset_name: pd.DataFrame(),
    )

    response = client.post(
        "/analyze",
        json={
            "dataset_name": "missing_dataset",
            "current_skills": ["Python"],
            "target_roles": ["Data Scientist"],
            "location": "Any",
            "experience_level": "Any",
        },
    )

    assert response.status_code == 404
    assert "missing_dataset" in response.json()["detail"]

def test_create_analysis_run_saves_and_returns_the_run(monkeypatch) -> None:
    saved_calls = []

    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "save_analysis_run",
        lambda **kwargs: saved_calls.append(kwargs) or 1,
    )
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "load_analysis_run",
        lambda analysis_run_id: make_saved_analysis_run(),
    )

    response = client.post(
        "/analysis-runs",
        json={
            "dataset_name": "sample_jobs",
            "target_roles": ["Data Scientist"],
            "candidate_experience": "3-5 years",
            "current_skills": ["Python", "SQL"],
            "best_role": "Data Science",
            "weighted_match_score": 75.5,
            "top_missing_skill": "spark",
            "jobs_analyzed": 20,
            "recommended_skills": ["spark"],
            "role_scores": [{"role_category": "Data Science"}],
        },
    )

    assert response.status_code == 201
    assert response.json()["id"] == 1
    assert response.json()["candidate_experience"] == "3-5 years"

    # An omitted name falls back to a generated dated name.
    assert saved_calls[0]["name"].endswith("sample_jobs")
    assert saved_calls[0]["candidate_experience"] == "3-5 years"


def test_create_analysis_run_returns_503_when_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: False,
    )

    response = client.post(
        "/analysis-runs",
        json={"dataset_name": "sample_jobs"},
    )

    assert response.status_code == 503


def test_rename_and_delete_analysis_run(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "rename_analysis_run",
        lambda analysis_run_id, new_name: analysis_run_id == 1,
    )
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "delete_analysis_run",
        lambda analysis_run_id: analysis_run_id == 1,
    )

    rename_response = client.patch(
        "/analysis-runs/1",
        json={"new_name": "My saved check"},
    )

    assert rename_response.status_code == 200
    assert rename_response.json()["name"] == "My saved check"

    delete_response = client.delete("/analysis-runs/1")

    assert delete_response.status_code == 200
    assert delete_response.json()["deleted"] is True

    # Unknown ids are reported rather than silently succeeding.
    assert (
        client.patch("/analysis-runs/404", json={"new_name": "x"}).status_code == 404
    )
    assert client.delete("/analysis-runs/404").status_code == 404


def test_list_analysis_runs_returns_saved_runs(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "list_analysis_runs",
        lambda: [make_saved_analysis_run()],
    )

    response = client.get("/analysis-runs")

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1
    assert data[0]["id"] == 1
    assert data[0]["name"] == "analysis_20260101_data_science_sample_jobs"
    assert data[0]["dataset_name"] == "sample_jobs"
    assert data[0]["target_roles"] == ["Data Scientist"]
    assert data[0]["candidate_experience"] == "3-5 years"
    assert data[0]["current_skills"] == ["Python", "SQL", "Pandas"]
    assert data[0]["best_role"] == "Data Science"
    assert data[0]["weighted_match_score"] == 75.5
    assert data[0]["top_missing_skill"] == "spark"
    assert data[0]["jobs_analyzed"] == 20
    assert data[0]["recommended_skills"] == ["spark", "statistics"]
    assert "role_scores" in data[0]
    assert "created_at" in data[0]


def test_list_analysis_runs_supports_filter_sort_and_pagination(monkeypatch) -> None:
    first_run = make_saved_analysis_run()
    second_run = {
        **make_saved_analysis_run(),
        "id": 2,
        "name": "analysis_20260102_backend_sample_jobs",
        "jobs_analyzed": 5,
        "weighted_match_score": 40.0,
        "created_at": datetime(2026, 1, 2, tzinfo=UTC),
    }
    third_run = {
        **make_saved_analysis_run(),
        "id": 3,
        "name": "analysis_20260103_backend_other_dataset",
        "dataset_name": "other_dataset",
        "jobs_analyzed": 1,
        "weighted_match_score": 10.0,
        "created_at": datetime(2026, 1, 3, tzinfo=UTC),
    }

    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "list_analysis_runs",
        lambda: [first_run, second_run, third_run],
    )

    response = client.get(
        "/analysis-runs",
        params={
            "dataset_name": "sample_jobs",
            "sort_by": "jobs_analyzed",
            "sort_order": "asc",
            "limit": 1,
            "offset": 1,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1
    assert data[0]["id"] == 1
    assert data[0]["jobs_analyzed"] == 20


def test_list_analysis_runs_validates_query_parameters() -> None:
    response = client.get(
        "/analysis-runs",
        params={
            "sort_by": "unsupported_field",
            "offset": -1,
        },
    )

    assert response.status_code == 422


def test_list_analysis_runs_returns_503_when_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: False,
    )

    response = client.get("/analysis-runs")

    assert response.status_code == 503
    assert "PostgreSQL is unavailable" in response.json()["detail"]


def test_get_analysis_run_returns_saved_run(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: True,
    )

    def fake_load_analysis_run(analysis_run_id: int) -> dict:
        assert analysis_run_id == 1
        return make_saved_analysis_run()

    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "load_analysis_run",
        fake_load_analysis_run,
    )

    response = client.get("/analysis-runs/1")

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == 1
    assert data["dataset_name"] == "sample_jobs"
    assert data["target_roles"] == ["Data Scientist"]
    assert data["candidate_experience"] == "3-5 years"
    assert data["current_skills"] == ["Python", "SQL", "Pandas"]
    assert data["best_role"] == "Data Science"
    assert data["recommended_skills"] == ["spark", "statistics"]


def test_get_analysis_run_returns_404_when_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "load_analysis_run",
        lambda analysis_run_id: None,
    )

    response = client.get("/analysis-runs/999")

    assert response.status_code == 404
    assert "Analysis run 999 was not found" in response.json()["detail"]


def test_get_analysis_run_returns_503_when_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        analysis_run_service.database_repository,
        "check_database_connection",
        lambda: False,
    )

    response = client.get("/analysis-runs/1")

    assert response.status_code == 503
    assert "PostgreSQL is unavailable" in response.json()["detail"]

def test_upload_dataset_saves_processed_jobs(monkeypatch) -> None:
    saved_datasets = []

    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        dataset_service.database_repository,
        "save_uploaded_dataset_from_dataframe",
        lambda **kwargs: saved_datasets.append(kwargs) or "uploaded_sample",
    )

    with open("data/examples/sample_upload_jobs.csv", "rb") as upload_file:
        response = client.post(
            "/datasets",
            files={"file": ("sample_upload_jobs.csv", upload_file.read(), "text/csv")},
            data={"dataset_name": "uploaded sample"},
        )

    assert response.status_code == 201
    assert response.json()["dataset_name"] == "uploaded_sample"
    assert response.json()["job_count"] > 0

    # The CSV is processed before saving, so extracted skills are present.
    assert "extracted_skills" in saved_datasets[0]["df"].columns


def test_upload_dataset_rejects_invalid_uploads(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )

    non_csv_response = client.post(
        "/datasets",
        files={"file": ("jobs.txt", b"title,company\n", "text/plain")},
        data={"dataset_name": "invalid"},
    )

    assert non_csv_response.status_code == 400
    assert "CSV file" in non_csv_response.json()["detail"]

    missing_columns_response = client.post(
        "/datasets",
        files={"file": ("jobs.csv", b"title,company\nEngineer,Acme\n", "text/csv")},
        data={"dataset_name": "invalid"},
    )

    assert missing_columns_response.status_code == 400
    assert "missing required columns" in missing_columns_response.json()["detail"]


def test_delete_dataset_deletes_uploaded_dataset(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )

    def fake_delete_dataset(dataset_name: str) -> bool:
        assert dataset_name == "uploaded_20260101_sample_jobs"
        return True

    monkeypatch.setattr(
        dataset_service.database_repository,
        "delete_dataset",
        fake_delete_dataset,
    )

    response = client.delete("/datasets/uploaded_20260101_sample_jobs")

    assert response.status_code == 200

    data = response.json()

    assert data["dataset_name"] == "uploaded_20260101_sample_jobs"
    assert data["deleted"] is True


def test_delete_dataset_returns_404_when_dataset_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        dataset_service.database_repository,
        "delete_dataset",
        lambda dataset_name: False,
    )

    response = client.delete("/datasets/missing_dataset")

    assert response.status_code == 404
    assert "missing_dataset" in response.json()["detail"]


def test_delete_dataset_returns_400_for_protected_dataset(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )

    def fake_delete_dataset(dataset_name: str) -> bool:
        raise ValueError("Only uploaded CSV datasets can be deleted.")

    monkeypatch.setattr(
        dataset_service.database_repository,
        "delete_dataset",
        fake_delete_dataset,
    )

    response = client.delete("/datasets/sample_jobs")

    assert response.status_code == 400
    assert "Only uploaded CSV datasets can be deleted" in response.json()["detail"]


def test_delete_dataset_returns_503_when_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: False,
    )

    response = client.delete("/datasets/uploaded_20260101_sample_jobs")

    assert response.status_code == 503
    assert "PostgreSQL is unavailable" in response.json()["detail"]


def test_rename_dataset_renames_uploaded_dataset(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )

    def fake_rename_dataset(dataset_name: str, new_name: str) -> bool:
        assert dataset_name == "uploaded_20260101_sample_jobs"
        assert new_name == "My Custom Dataset"
        return True

    monkeypatch.setattr(
        dataset_service.database_repository,
        "rename_dataset",
        fake_rename_dataset,
    )

    response = client.patch(
        "/datasets/uploaded_20260101_sample_jobs",
        json={"new_name": "My Custom Dataset"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["old_name"] == "uploaded_20260101_sample_jobs"
    assert data["new_name"] == "my_custom_dataset"
    assert data["renamed"] is True


def test_rename_dataset_returns_404_when_dataset_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        dataset_service.database_repository,
        "rename_dataset",
        lambda dataset_name, new_name: False,
    )

    response = client.patch(
        "/datasets/missing_dataset",
        json={"new_name": "renamed_dataset"},
    )

    assert response.status_code == 404
    assert "missing_dataset" in response.json()["detail"]


def test_rename_dataset_returns_400_for_protected_dataset(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )

    def fake_rename_dataset(dataset_name: str, new_name: str) -> bool:
        raise ValueError("Only uploaded CSV datasets can be renamed.")

    monkeypatch.setattr(
        dataset_service.database_repository,
        "rename_dataset",
        fake_rename_dataset,
    )

    response = client.patch(
        "/datasets/sample_jobs",
        json={"new_name": "renamed_sample"},
    )

    assert response.status_code == 400
    assert "Only uploaded CSV datasets can be renamed" in response.json()["detail"]


def test_rename_dataset_returns_400_for_duplicate_target_name(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: True,
    )

    def fake_rename_dataset(dataset_name: str, new_name: str) -> bool:
        raise ValueError("Dataset name 'existing_dataset' already exists.")

    monkeypatch.setattr(
        dataset_service.database_repository,
        "rename_dataset",
        fake_rename_dataset,
    )

    response = client.patch(
        "/datasets/uploaded_20260101_sample_jobs",
        json={"new_name": "existing_dataset"},
    )

    assert response.status_code == 400
    assert "already exists" in response.json()["detail"]


def test_rename_dataset_returns_503_when_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        dataset_service.database_repository,
        "check_database_connection",
        lambda: False,
    )

    response = client.patch(
        "/datasets/uploaded_20260101_sample_jobs",
        json={"new_name": "renamed_dataset"},
    )

    assert response.status_code == 503
    assert "PostgreSQL is unavailable" in response.json()["detail"]


def test_reading_one_job_returns_its_description() -> None:
    """The list leaves descriptions out; the detail carries exactly one.

    Also pins the route under /jobs. Mounted at the root it was a catch-all
    that answered /saved-jobs and everything else beside it.
    """
    listing = client.get("/jobs", params={"dataset_name": "canada_snapshot", "limit": 1})

    assert listing.status_code == 200

    first = listing.json()["jobs"][0]

    assert "description" not in first
    # The employer's mark is looked up from this, so the list carries it.
    assert first["company_domain"]

    detail = client.get(
        f"/jobs/{first['job_id']}",
        params={"dataset_name": "canada_snapshot"},
    )

    assert detail.status_code == 200
    assert detail.json()["job_id"] == first["job_id"]
    assert len(detail.json()["description"]) > 0

    assert client.get("/jobs/does-not-exist").status_code == 404


def test_a_posting_missing_its_formatted_description_reads_its_own_words(
    monkeypatch,
    sample_processed_jobs_df,
) -> None:
    """A missing value reaches the service as NaN rather than as nothing.

    Read with `or ""` that survived as the string "nan", and because the
    formatted description is preferred over the plain one, "nan" was what a
    reader saw in place of a posting that did carry its own words.
    """
    jobs = sample_processed_jobs_df.copy()
    # Staged rather than hunted for in the bundled dataset. Whether any live
    # posting happens to arrive without a formatted body changes with every
    # weekly refresh, and when the snapshot was rebuilt none did, so the
    # refresh failed on a missing fixture rather than on this behaviour.
    jobs["description_formatted"] = [
        "<p>Build REST APIs.</p>",
        float("nan"),
        "<p>Build dashboards.</p>",
    ]

    monkeypatch.setattr(
        job_listing_service,
        "load_jobs_for_analysis",
        lambda dataset_name: ("canada_snapshot", jobs),
    )

    detail = job_listing_service.get_job(
        dataset_name="canada_snapshot",
        job_id="job-ml-1",
    )

    assert detail["description_formatted"] == ""
    assert detail["description"]
    assert "nan" not in detail["description_formatted"]


def test_saving_a_job_twice_keeps_one_copy(monkeypatch) -> None:
    """A second click on the bookmark is not an error, and changes nothing.

    The answer describes the row that is held rather than what the click
    sent, so a re-save cannot appear to blank out the details.
    """
    stored: dict[str, dict] = {}

    def fake_save_job(**kwargs):
        key = (kwargs["dataset_name"], kwargs["job_id"])

        if key not in stored:
            stored[key] = {"id": len(stored) + 1, "created_at": None, **kwargs}

        return stored[key]

    monkeypatch.setattr(
        saved_job_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        saved_job_service.database_repository,
        "save_job",
        fake_save_job,
    )

    payload = {
        "job_id": "job-1",
        "dataset_name": "canada_snapshot",
        "title": "Applied AI Engineer",
        "company": "Cohere",
        # Kept alongside the title so the saved list can draw and filter the
        # row once the posting behind it has left the dataset.
        "date_posted": "2026-08-07",
        "experience_level": "Mid Level",
    }

    first = client.post("/saved-jobs", json=payload)
    second = client.post("/saved-jobs", json={**payload, "title": "", "company": ""})

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["title"] == "Applied AI Engineer"
    assert len(stored) == 1

    assert first.json()["date_posted"] == "2026-08-07"
    assert first.json()["experience_level"] == "Mid Level"
    assert stored[("canada_snapshot", "job-1")]["experience_level"] == "Mid Level"


def test_unsaving_a_job_that_was_never_saved_is_a_404(monkeypatch) -> None:
    monkeypatch.setattr(
        saved_job_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        saved_job_service.database_repository,
        "delete_saved_job",
        lambda **kwargs: False,
    )

    response = client.delete("/saved-jobs/missing?dataset_name=canada_snapshot")

    assert response.status_code == 404


def test_saved_only_listing_keeps_a_posting_the_dataset_has_dropped(
    monkeypatch,
) -> None:
    """A save outlives the posting it came from.

    The dataset row is preferred while it exists, because it is the fresher
    of the two. Once the posting has gone the copied details stand in on
    their own, which is the reason they are copied at all.
    """
    listing = client.get(
        "/jobs",
        params={"dataset_name": "canada_snapshot", "limit": 1},
    )
    still_listed = listing.json()["jobs"][0]

    saved_rows = [
        {
            "job_id": "retired:posting:1",
            "title": "Retired Data Engineer",
            "company": "Gone Corp",
            "location": "Toronto, ON",
            "source_url": "https://example.com/retired",
            "date_posted": "2026-01-01",
            "experience_level": "Senior",
        },
        {
            "job_id": still_listed["job_id"],
            "title": still_listed["title"],
            "company": still_listed["company"],
            "location": still_listed["location"],
            "source_url": still_listed["source_url"],
            "date_posted": still_listed["date_posted"],
            "experience_level": still_listed["experience_level"],
        },
    ]

    monkeypatch.setattr(
        job_listing_service.database_repository,
        "check_database_connection",
        lambda: True,
    )
    monkeypatch.setattr(
        job_listing_service.database_repository,
        "list_saved_jobs",
        lambda dataset_name=None: saved_rows,
    )

    response = client.get(
        "/jobs",
        params={"dataset_name": "canada_snapshot", "saved_only": "true"},
    )

    assert response.status_code == 200

    data = response.json()
    returned = {job["job_id"]: job for job in data["jobs"]}

    assert data["total"] == 2
    assert set(returned) == {"retired:posting:1", still_listed["job_id"]}

    # The dropped posting reads from its snapshot alone.
    retired = returned["retired:posting:1"]
    assert retired["title"] == "Retired Data Engineer"
    assert retired["company"] == "Gone Corp"
    assert retired["experience_level"] == "Senior"

    # The one still in the dataset keeps everything the dataset knows.
    assert returned[still_listed["job_id"]]["company_domain"]

    # Filters run over the saved set the same way they run over the dataset.
    narrowed = client.get(
        "/jobs",
        params={
            "dataset_name": "canada_snapshot",
            "saved_only": "true",
            "company": "Gone Corp",
        },
    )

    assert [job["job_id"] for job in narrowed.json()["jobs"]] == [
        "retired:posting:1"
    ]


def test_saved_jobs_return_503_when_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        saved_job_service.database_repository,
        "check_database_connection",
        lambda: False,
    )

    assert client.get("/saved-jobs").status_code == 503
    assert (
        client.post(
            "/saved-jobs",
            json={"job_id": "job-1", "dataset_name": "canada_snapshot"},
        ).status_code
        == 503
    )


def analyze_early_career(**overrides) -> dict:
    response = client.post(
        "/analyze",
        json={
            "current_skills": ["Python", "SQL"],
            "dataset_name": "early_career_global",
            **overrides,
        },
    )

    assert response.status_code == 200
    return response.json()


def test_unreadable_postings_are_listed_apart_from_the_ranking() -> None:
    data = analyze_early_career()

    # Newest first. Left out: the posting that was read, the same opening listed
    # again under another link, and a link that is not a web address.
    assert [job["company"] for job in data["unreadable_jobs"]] == [
        "Contoso",
        "Northwind",
    ]
    assert not {"Contoso", "Northwind"} & {
        job["company"] for job in data["top_matching_jobs"]
    }
    assert data["jobs_analyzed"] == sum(
        role["sample_size"] for role in data["role_scores"]
    )


def test_unreadable_postings_follow_the_search_filters() -> None:
    data = analyze_early_career(target_roles=["Software Engineer", "Data Engineer"])

    assert [job["company"] for job in data["unreadable_jobs"]] == ["Contoso"]


def test_other_datasets_have_no_unreadable_postings() -> None:
    data = analyze_early_career(dataset_name="canada_snapshot")

    assert data["unreadable_jobs"] == []


def test_unreadable_postings_do_not_wear_the_job_boards_logo() -> None:
    domains = {
        job["company"]: job["company_domain"]
        for job in analyze_early_career()["unreadable_jobs"]
    }

    assert domains["Contoso"] == "contoso.com"
