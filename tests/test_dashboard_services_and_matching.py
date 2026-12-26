from io import BytesIO

import pandas as pd
import pytest
from pypdf import PdfReader

from src.analysis.job_services import (
    MAX_UPLOADED_CSV_BYTES,
    MAX_UPLOADED_CSV_ROWS,
    filter_jobs,
    get_available_locations,
    generate_candidate_report_markdown,
    generate_candidate_report_pdf,
    get_candidate_fit_summary,
    get_job_match_details,
    get_positive_job_matches,
    get_recommended_skills,
    rank_jobs_by_hybrid_search_query,
    rank_jobs_by_search_query,
    rank_jobs_by_semantic_search_query,
    read_uploaded_jobs_csv,
    validate_uploaded_jobs_file,
    validate_uploaded_jobs_csv,
)
from src.matching.match_engine import (
    build_role_skill_weights,
    score_roles,
)


def make_sample_jobs_df() -> pd.DataFrame:
    """Create a small processed-style jobs dataframe for tests."""

    return pd.DataFrame(
        [
            {
                "title": "Data Scientist",
                "clean_title": "data scientist",
                "company": "Northstar Analytics",
                "location": "Toronto ON",
                "experience_level": "Entry Level",
                "role_category": "Data Science",
                "extracted_skills": ["Python", "SQL", "Pandas", "statistics"],
                "skills_text": "Python, SQL, Pandas, statistics",
            },
            {
                "title": "Machine Learning Engineer",
                "clean_title": "machine learning engineer",
                "company": "Vector AI",
                "location": "Vancouver BC",
                "experience_level": "Entry Level",
                "role_category": "AI/ML",
                "extracted_skills": ["Python", "PyTorch", "Docker", "AWS"],
                "skills_text": "Python, PyTorch, Docker, AWS",
            },
            {
                "title": "AWS Cloud Engineer",
                "clean_title": "aws cloud engineer",
                "company": "CloudWorks",
                "location": "Toronto ON",
                "experience_level": "Entry Level",
                "role_category": "Cloud/AWS",
                "extracted_skills": ["AWS", "Docker", "Terraform", "Lambda"],
                "skills_text": "AWS, Docker, Terraform, Lambda",
            },
            {
                "title": "Backend Developer",
                "clean_title": "backend developer",
                "company": "APIForge",
                "location": "Montreal QC",
                "experience_level": "Mid Level",
                "role_category": "Software Engineering",
                "extracted_skills": ["Python", "REST APIs", "PostgreSQL", "Docker"],
                "skills_text": "Python, REST APIs, PostgreSQL, Docker",
            },
        ]
    )


def test_filter_jobs_by_target_role_location_and_experience() -> None:
    jobs_df = make_sample_jobs_df()

    filtered_df = filter_jobs(
        df=jobs_df,
        target_roles=["Data Scientist"],
        location="Toronto ON",
        experience_level="Entry Level",
    )

    assert len(filtered_df) == 1
    assert filtered_df.iloc[0]["title"] == "Data Scientist"
    assert filtered_df.iloc[0]["location"] == "Toronto ON"


def test_filter_jobs_matches_a_place_exactly_not_by_word() -> None:
    """A place selects its own postings, not every one sharing a word.

    "Canada" used to drag in "Remote, Canada" and "Ontario, Canada", and
    "Toronto, ON" dragged in Montreal, because "on" is inside it.
    """
    jobs_df = pd.DataFrame(
        [
            {"title": "A", "location": "Canada"},
            {"title": "B", "location": "Remote, Canada"},
            {"title": "C", "location": "Ontario, Canada"},
            {"title": "D", "location": "Toronto, ON"},
            {"title": "E", "location": "Montreal, QC"},
            {"title": "F", "location": "Madison, WI; Seattle, WA; Austin, TX"},
        ]
    )

    def locations_for(location: str) -> list[str]:
        return sorted(
            filter_jobs(
                df=jobs_df,
                target_roles=[],
                location=location,
                experience_level="Any",
            )["location"]
        )

    assert locations_for("Canada") == ["Canada"]
    assert locations_for("Remote, Canada") == ["Remote, Canada"]
    assert locations_for("Ontario, Canada") == ["Ontario, Canada"]
    assert locations_for("Toronto, ON") == ["Toronto, ON"]
    # Free text nobody counted still falls back to the looser match.
    assert locations_for("Toronto") == ["Toronto, ON"]

    # A posting open in three cities is selected by any of them. The options
    # are the places, not the string that listed them: offering the whole
    # string meant picking it matched on the words inside it, and "in" is a
    # substring of "Austin, TX".
    offered = get_available_locations(jobs_df)

    assert "Madison, WI; Seattle, WA; Austin, TX" not in offered
    assert {"Madison, WI", "Seattle, WA", "Austin, TX"}.issubset(offered)

    for city in ("Madison, WI", "Seattle, WA", "Austin, TX"):
        assert locations_for(city) == ["Madison, WI; Seattle, WA; Austin, TX"]


def test_filter_jobs_matches_an_employer_in_full() -> None:
    """Several employers are named after tools other postings ask for.

    Searching for the name returns those other postings too, so the employer
    filter matches the company column whole instead.
    """
    jobs_df = pd.DataFrame(
        [
            {"title": "A", "company": "MongoDB", "description": "databases"},
            {"title": "B", "company": "MongoDB", "description": "databases"},
            {"title": "C", "company": "Global Relay", "description": "uses MongoDB"},
            {"title": "D", "company": "Float", "description": "billing with Stripe"},
        ]
    )

    def companies_for(company: str) -> list[str]:
        return sorted(
            filter_jobs(
                df=jobs_df,
                target_roles=[],
                location="Any",
                experience_level="Any",
                company=company,
            )["company"]
        )

    assert companies_for("MongoDB") == ["MongoDB", "MongoDB"]
    assert companies_for("Global Relay") == ["Global Relay"]
    # Matched whole and without regard to case.
    assert companies_for("float") == ["Float"]
    assert companies_for("Any") == sorted(jobs_df["company"])


def test_filter_jobs_allows_any_location_and_experience() -> None:
    jobs_df = make_sample_jobs_df()

    filtered_df = filter_jobs(
        df=jobs_df,
        target_roles=["Cloud Engineer"],
        location="Any",
        experience_level="Any",
    )

    assert len(filtered_df) == 1

    returned_titles = set(filtered_df["title"].tolist())

    assert "AWS Cloud Engineer" in returned_titles
    assert "Machine Learning Engineer" not in returned_titles


def test_rank_jobs_by_search_query_uses_multiple_text_fields() -> None:
    jobs_df = make_sample_jobs_df()

    ranked_df = rank_jobs_by_search_query(
        jobs_df,
        "backend PostgreSQL",
    )

    assert ranked_df["title"].tolist() == ["Backend Developer"]
    assert ranked_df.iloc[0]["search_relevance"] > 0


def test_rank_jobs_by_search_query_returns_empty_for_unmatched_query() -> None:
    ranked_df = rank_jobs_by_search_query(
        make_sample_jobs_df(),
        "quantum cryptography",
    )

    assert ranked_df.empty
    assert "search_relevance" in ranked_df.columns


def test_rank_jobs_by_search_query_preserves_skill_punctuation() -> None:
    jobs_df = pd.DataFrame(
        [
            {
                "title": "Platform Engineer",
                "skills_text": "C#, .NET, CI/CD",
                "description": "Build deployment tooling.",
            },
            {
                "title": "Frontend Engineer",
                "skills_text": "JavaScript, React",
                "description": "Build web interfaces.",
            },
        ]
    )

    ranked_df = rank_jobs_by_search_query(jobs_df, "C# CI/CD")

    assert ranked_df["title"].tolist() == ["Platform Engineer"]


def test_rank_jobs_by_search_query_requires_dataset_location_intent() -> None:
    jobs_df = pd.DataFrame(
        [
            {
                "title": "Data Analyst",
                "company": "TorontoCo",
                "location": "Toronto, ON",
                "city": "Toronto",
                "province": "ON",
                "skills_text": "SQL, Tableau",
                "description": "Analyze customer data.",
            },
            {
                "title": "Data Analyst",
                "company": "CalgaryCo",
                "location": "Calgary, AB",
                "city": "Calgary",
                "province": "AB",
                "skills_text": "SQL, Tableau",
                "description": "Analyze customer data.",
            },
        ]
    )

    ranked_df = rank_jobs_by_search_query(
        jobs_df,
        "data analyst Toronto",
    )

    assert ranked_df["company"].tolist() == ["TorontoCo"]


def test_rank_jobs_by_search_query_supports_location_only_query() -> None:
    ranked_df = rank_jobs_by_search_query(
        make_sample_jobs_df(),
        "Vancouver",
    )

    assert ranked_df["title"].tolist() == [
        "Machine Learning Engineer"
    ]


def test_rank_jobs_by_semantic_search_query_matches_conceptual_terms() -> None:
    ranked_df = rank_jobs_by_semantic_search_query(
        make_sample_jobs_df(),
        "server-side database APIs",
    )

    assert ranked_df.iloc[0]["title"] == "Backend Developer"
    assert ranked_df.iloc[0]["semantic_relevance"] > 0
    assert ranked_df.iloc[0]["search_relevance"] == ranked_df.iloc[0][
        "semantic_relevance"
    ]


def test_rank_jobs_by_hybrid_search_query_combines_relevance_scores() -> None:
    ranked_df = rank_jobs_by_hybrid_search_query(
        make_sample_jobs_df(),
        "backend PostgreSQL",
    )

    assert ranked_df.iloc[0]["title"] == "Backend Developer"
    assert ranked_df.iloc[0]["tfidf_relevance"] > 0
    assert ranked_df.iloc[0]["semantic_relevance"] > 0
    assert ranked_df.iloc[0]["search_relevance"] > 0


def test_filter_jobs_combines_free_text_and_structured_filters() -> None:
    filtered_df = filter_jobs(
        df=make_sample_jobs_df(),
        target_roles=["Cloud Engineer"],
        location="Toronto ON",
        experience_level="Entry Level",
        search_query="AWS Terraform",
    )

    assert filtered_df["title"].tolist() == ["AWS Cloud Engineer"]
    assert filtered_df.iloc[0]["search_relevance"] > 0


def test_filter_jobs_supports_semantic_search_mode() -> None:
    filtered_df = filter_jobs(
        df=make_sample_jobs_df(),
        target_roles=[],
        location="Any",
        experience_level="Any",
        search_query="server-side database APIs",
        search_mode="semantic",
    )

    assert filtered_df.iloc[0]["title"] == "Backend Developer"
    assert filtered_df.iloc[0]["semantic_relevance"] > 0


def test_filter_jobs_semantic_mode_rejects_generic_role_word_noise() -> None:
    filtered_df = filter_jobs(
        df=make_sample_jobs_df(),
        target_roles=[],
        location="Any",
        experience_level="Any",
        search_query="quantum banana engineer",
        search_mode="semantic",
    )

    assert filtered_df.empty
    assert "semantic_relevance" in filtered_df.columns


def test_filter_jobs_does_not_match_only_generic_engineer_word() -> None:
    jobs_df = make_sample_jobs_df()

    filtered_df = filter_jobs(
        df=jobs_df,
        target_roles=["Software Engineer"],
        location="Any",
        experience_level="Any",
    )

    returned_titles = set(filtered_df["title"].tolist())

    assert "Machine Learning Engineer" not in returned_titles
    assert "AWS Cloud Engineer" not in returned_titles


def test_filter_jobs_requires_role_family_for_data_science_and_engineering() -> None:
    jobs_df = pd.DataFrame(
        [
            {
                "title": "Data Analyst",
                "clean_title": "data analyst",
                "company": "InsightCo",
                "location": "Remote",
                "experience_level": "Entry Level",
            },
            {
                "title": "Data Scientist",
                "clean_title": "data scientist",
                "company": "ScienceCo",
                "location": "Remote",
                "experience_level": "Entry Level",
            },
            {
                "title": "Data Engineer",
                "clean_title": "data engineer",
                "company": "PipelineCo",
                "location": "Remote",
                "experience_level": "Entry Level",
            },
        ]
    )

    data_science_df = filter_jobs(
        df=jobs_df,
        target_roles=["Data Scientist"],
        location="Any",
        experience_level="Any",
    )

    data_engineering_df = filter_jobs(
        df=jobs_df,
        target_roles=["Data Engineer"],
        location="Any",
        experience_level="Any",
    )

    assert data_science_df["title"].tolist() == ["Data Scientist"]
    assert data_engineering_df["title"].tolist() == ["Data Engineer"]


def test_filter_jobs_avoids_substring_and_overbroad_cloud_matches() -> None:
    jobs_df = pd.DataFrame(
        [
            {
                "title": "Treasury Finance AI and Quantitative Analytics",
                "clean_title": "treasury finance ai and quantitative analytics",
                "company": "AICo",
                "location": "Remote",
                "experience_level": "Entry Level",
            },
            {
                "title": "Software Engineer, Security Analytics Infrastructure",
                "clean_title": "software engineer, security analytics infrastructure",
                "company": "SecurityCo",
                "location": "Remote",
                "experience_level": "Entry Level",
            },
            {
                "title": "Cloud Security Engineer",
                "clean_title": "cloud security engineer",
                "company": "CloudCo",
                "location": "Remote",
                "experience_level": "Entry Level",
            },
            {
                "title": "Cloud Data Engineer",
                "clean_title": "cloud data engineer",
                "company": "PipelineCo",
                "location": "Remote",
                "experience_level": "Entry Level",
            },
        ]
    )

    ai_roles_df = filter_jobs(
        df=jobs_df,
        target_roles=["AI Engineer"],
        location="Any",
        experience_level="Any",
    )

    cloud_data_roles_df = filter_jobs(
        df=jobs_df,
        target_roles=["Cloud Data Engineer"],
        location="Any",
        experience_level="Any",
    )

    assert ai_roles_df["title"].tolist() == [
        "Treasury Finance AI and Quantitative Analytics"
    ]
    assert cloud_data_roles_df["title"].tolist() == ["Cloud Data Engineer"]


def test_get_job_match_details_calculates_job_level_scores() -> None:
    jobs_df = make_sample_jobs_df()

    job_match_df = get_job_match_details(
        filtered_jobs=jobs_df,
        user_skills=["Python", "SQL", "Pandas"],
    )

    assert not job_match_df.empty
    assert "job_match_score" in job_match_df.columns
    assert "matched_skills_preview" in job_match_df.columns
    assert "missing_skills_preview" in job_match_df.columns
    assert "source_url" in job_match_df.columns
    assert "skill_match_score" in job_match_df.columns
    assert "candidate_experience" in job_match_df.columns
    assert "required_experience" in job_match_df.columns
    assert "experience_fit" in job_match_df.columns

    top_job = job_match_df.iloc[0]

    assert top_job["title"] == "Data Scientist"
    assert top_job["job_match_score"] == 75.0
    assert top_job["skill_match_score"] == 75.0
    assert top_job["candidate_experience"] == "Not specified"
    assert top_job["experience_fit"] == "Not assessed"
    assert top_job["matched_skills_count"] == 3
    assert top_job["missing_skills_count"] == 1


def test_get_job_match_details_explains_experience_fit() -> None:
    jobs_df = pd.DataFrame(
        [
            {
                "title": "Backend Engineer",
                "company": "APIForge",
                "location": "Toronto ON",
                "experience_level": "Senior Level",
                "role_category": "Software Engineering",
                "description": (
                    "Required qualifications include 5+ years of professional "
                    "experience building backend APIs."
                ),
                "extracted_skills": ["Python", "REST APIs", "PostgreSQL"],
                "skills_text": "Python, REST APIs, PostgreSQL",
            },
            {
                "title": "Junior Developer",
                "company": "StarterCo",
                "location": "Toronto ON",
                "experience_level": "Entry Level",
                "role_category": "Software Engineering",
                "description": (
                    "Our company has 10 years of experience helping customers "
                    "ship internal tools."
                ),
                "extracted_skills": ["Python", "REST APIs", "PostgreSQL"],
                "skills_text": "Python, REST APIs, PostgreSQL",
            },
            {
                "title": "Entry Level Software Developer",
                "company": "TenureCo",
                "location": "Toronto ON",
                "experience_level": "Entry Level",
                "role_category": "Software Engineering",
                "description": (
                    "Come experience why so many employees have been with us "
                    "for 5 to 10+ years and continue to make it their home."
                ),
                "extracted_skills": ["Python", "REST APIs", "PostgreSQL"],
                "skills_text": "Python, REST APIs, PostgreSQL",
            },
            {
                "title": "Cleared Software Engineer",
                "company": "ClearedCo",
                "location": "Toronto ON",
                "experience_level": "Entry Level",
                "role_category": "Software Engineering",
                "description": (
                    "Required skills: must hold an active clearance with "
                    "polygraph (within last 5 years). No demonstrated "
                    "experience is required."
                ),
                "extracted_skills": ["Python", "REST APIs", "PostgreSQL"],
                "skills_text": "Python, REST APIs, PostgreSQL",
            },
            {
                "title": "Cloud Engineer 1",
                "company": "LadderCo",
                "location": "Toronto ON",
                "experience_level": "Any",
                "role_category": "Software Engineering",
                "description": (
                    "A bachelor's degree and 0 years of experience in cloud "
                    "engineering, or a minimum of 4 years of experience in a "
                    "related technical field."
                ),
                "extracted_skills": ["Python", "REST APIs", "PostgreSQL"],
                "skills_text": "Python, REST APIs, PostgreSQL",
            },
        ]
    )

    job_match_df = get_job_match_details(
        filtered_jobs=jobs_df,
        user_skills=["Python", "REST APIs", "PostgreSQL"],
        candidate_experience="3-5 years",
    )

    senior_job = job_match_df[job_match_df["title"] == "Backend Engineer"].iloc[0]
    junior_job = job_match_df[job_match_df["title"] == "Junior Developer"].iloc[0]

    assert senior_job["required_experience_years"] == 5
    assert senior_job["required_experience"] == "5+ years"
    assert senior_job["experience_requirement_source"] == "description"
    assert senior_job["experience_fit"] == "Close match"
    assert senior_job["experience_fit_score"] == 75.0

    assert junior_job["required_experience_years"] == 0
    assert junior_job["required_experience"] == "Entry Level inferred"
    assert junior_job["experience_requirement_source"] == "experience_level"
    assert junior_job["experience_fit"] == "Meets requirement"

    # How long the staff have stayed is not what the opening asks of the
    # reader. Read as a requirement, it turned an entry-level posting into a
    # ten-year stretch.
    tenure_job = job_match_df[job_match_df["company"] == "TenureCo"].iloc[0]

    assert tenure_job["required_experience_years"] == 0
    assert tenure_job["experience_fit"] == "Meets requirement"

    # A recency window on a credential, sitting beside a sentence saying the
    # role wants no experience at all.
    cleared_job = job_match_df[job_match_df["company"] == "ClearedCo"].iloc[0]

    assert cleared_job["required_experience_years"] == 0
    assert cleared_job["experience_fit"] == "Meets requirement"

    # Alternative routes in state one bar each, not several to clear at once.
    ladder_job = job_match_df[job_match_df["company"] == "LadderCo"].iloc[0]

    assert ladder_job["required_experience_years"] == 0
    assert ladder_job["experience_requirement_source"] == "description"


def test_get_job_match_details_explains_required_and_preferred_skills() -> None:
    jobs_df = pd.DataFrame(
        [
            {
                "title": "Backend Engineer",
                "company": "APIForge",
                "location": "Toronto ON",
                "experience_level": "Mid Level",
                "role_category": "Software Engineering",
                "description": (
                    "Required qualifications include Python and SQL. "
                    "Nice to have: Docker."
                ),
                "extracted_skills": ["Python", "SQL", "Docker"],
                "skills_text": "Python, SQL, Docker",
            }
        ]
    )

    job_match_df = get_job_match_details(
        filtered_jobs=jobs_df,
        user_skills=["Python"],
    )

    job_match = job_match_df.iloc[0]

    assert job_match["job_match_score"] == 40.0
    assert job_match["matched_required_skills"] == ["python"]
    assert job_match["missing_required_skills"] == ["sql"]
    assert job_match["matched_preferred_skills"] == []
    assert job_match["missing_preferred_skills"] == ["docker"]
    assert job_match["preferred_skill_coverage"] == 0.0


def test_get_positive_job_matches_excludes_zero_score_jobs() -> None:
    jobs_df = make_sample_jobs_df()

    job_match_df = get_job_match_details(
        filtered_jobs=jobs_df,
        user_skills=["PyTorch"],
    )

    positive_matches_df = get_positive_job_matches(job_match_df)

    assert not positive_matches_df.empty
    assert all(positive_matches_df["job_match_score"] > 0)
    assert "Data Scientist" not in set(positive_matches_df["title"])
    assert "Machine Learning Engineer" in set(positive_matches_df["title"])


def test_build_role_skill_weights_returns_weights_by_category() -> None:
    jobs_df = make_sample_jobs_df()

    role_skill_weights = build_role_skill_weights(jobs_df)

    assert "Data Science" in role_skill_weights
    assert "AI/ML" in role_skill_weights
    assert "Cloud/AWS" in role_skill_weights

    assert "python" in role_skill_weights["Data Science"]
    assert role_skill_weights["Data Science"]["python"] >= 1


def test_score_roles_returns_weighted_and_unweighted_scores() -> None:
    jobs_df = make_sample_jobs_df()

    role_scores_df = score_roles(
        jobs_df,
        user_skills=["Python", "SQL", "Pandas"],
    )

    assert not role_scores_df.empty

    expected_columns = {
        "role_category",
        "sample_size",
        "weighted_match_score",
        "unweighted_match_score",
        "matched_skills",
        "related_skills",
        "missing_skills",
        "matched_weight",
        "total_possible_weight",
        "role_skill_weights",
        "representative_job_count",
        "sample_confidence",
        "headline_eligible",
    }

    assert expected_columns.issubset(set(role_scores_df.columns))

    best_role = role_scores_df.iloc[0]["role_category"]
    assert best_role == "Data Science"


def test_get_recommended_skills_excludes_user_skills() -> None:
    jobs_df = make_sample_jobs_df()
    role_skill_weights = build_role_skill_weights(jobs_df)

    recommended_skills_df = get_recommended_skills(
        jobs_df=jobs_df,
        user_skills=["Python", "SQL"],
        role_skill_weights=role_skill_weights,
        top_n=10,
    )

    assert not recommended_skills_df.empty
    assert "skill" in recommended_skills_df.columns
    assert "score" in recommended_skills_df.columns
    assert "job_count" in recommended_skills_df.columns
    assert "avg_weight" in recommended_skills_df.columns

    recommended_skills = {
        skill.lower()
        for skill in recommended_skills_df["skill"].tolist()
    }

    assert "python" not in recommended_skills
    assert "sql" not in recommended_skills
    assert "docker" in recommended_skills

    # Ranked by the count the chart draws. Ranking by the weighted score put
    # a skill twelve postings asked for above one fifteen asked for, so the
    # leading bar was not the tallest one.
    job_counts = recommended_skills_df["job_count"].tolist()

    assert job_counts == sorted(job_counts, reverse=True)

def test_score_roles_returns_zero_for_empty_user_skills() -> None:
    jobs_df = make_sample_jobs_df()

    role_scores_df = score_roles(
        jobs_df,
        user_skills=[],
    )

    assert not role_scores_df.empty
    assert all(role_scores_df["weighted_match_score"] == 0)
    assert all(role_scores_df["unweighted_match_score"] == 0)

def test_get_recommended_skills_empty_when_user_has_all_skills() -> None:
    jobs_df = make_sample_jobs_df()
    role_skill_weights = build_role_skill_weights(jobs_df)

    all_skills = [
        "Python",
        "SQL",
        "Pandas",
        "statistics",
        "PyTorch",
        "Docker",
        "AWS",
        "Terraform",
        "Lambda",
        "REST APIs",
        "PostgreSQL",
    ]

    recommended_skills_df = get_recommended_skills(
        jobs_df=jobs_df,
        user_skills=all_skills,
        role_skill_weights=role_skill_weights,
        top_n=10,
    )

    assert recommended_skills_df.empty


def test_candidate_fit_summary_handles_zero_skill_overlap() -> None:
    jobs_df = pd.DataFrame(
        [
            {
                "title": "Backend Software Engineer",
                "clean_title": "backend software engineer",
                "company": "TestCo",
                "location": "Remote",
                "experience_level": "Senior",
                "role_category": "Software Engineering",
                "extracted_skills": ["Go", "Java", "SQL"],
                "skills_text": "Go, Java, SQL",
            }
        ]
    )

    role_skill_weights = build_role_skill_weights(jobs_df)
    role_scores_df = score_roles(jobs_df, user_skills=["Python", "Docker"])
    recommended_skills_df = get_recommended_skills(
        jobs_df=jobs_df,
        user_skills=["Python", "Docker"],
        role_skill_weights=role_skill_weights,
        top_n=3,
    )

    summary = get_candidate_fit_summary(
        filtered_jobs=jobs_df,
        role_scores_df=role_scores_df,
        recommended_skills_df=recommended_skills_df,
    )

    assert "no overlap" in summary["summary"]
    assert "strongest fit" not in summary["summary"]
    assert summary["matched_skills"] == []
    assert summary["missing_skills"]


def test_filter_jobs_returns_empty_for_no_matches() -> None:
    jobs_df = make_sample_jobs_df()

    filtered_df = filter_jobs(
        df=jobs_df,
        target_roles=["Cybersecurity Analyst"],
        location="Ottawa ON",
        experience_level="Senior Level",
    )

    assert filtered_df.empty

def test_validate_uploaded_jobs_csv_accepts_valid_file() -> None:
    uploaded_df = pd.DataFrame(
        [
            {
                "title": "Data Scientist",
                "company": "TestCo",
                "location": "Toronto ON",
                "description": "Analyze data using Python, SQL, Pandas, and statistics.",
                "experience_level": "Entry Level",
            }
        ]
    )

    is_valid, message = validate_uploaded_jobs_csv(uploaded_df)

    assert is_valid is True
    assert message == "Uploaded CSV is valid."


def test_validate_uploaded_jobs_csv_rejects_missing_required_columns() -> None:
    uploaded_df = pd.DataFrame(
        [
            {
                "job_title": "Data Scientist",
                "company": "TestCo",
                "location": "Toronto ON",
                "description": "Analyze data using Python and SQL.",
            }
        ]
    )

    is_valid, message = validate_uploaded_jobs_csv(uploaded_df)

    assert is_valid is False
    assert "missing required columns" in message
    assert "experience_level" in message
    assert "title" in message


def test_validate_uploaded_jobs_csv_rejects_blank_required_values() -> None:
    uploaded_df = pd.DataFrame(
        [
            {
                "title": "Data Scientist",
                "company": "",
                "location": "Toronto ON",
                "description": "Analyze data using Python and SQL.",
                "experience_level": "Entry Level",
            }
        ]
    )

    is_valid, message = validate_uploaded_jobs_csv(uploaded_df)

    assert is_valid is False
    assert "blank values" in message
    assert "company" in message


def test_validate_uploaded_jobs_file_rejects_non_csv_extension(tmp_path) -> None:
    upload_path = tmp_path / "jobs.txt"
    upload_path.write_text(
        "title,company,location,description,experience_level\n"
    )

    is_valid, message = validate_uploaded_jobs_file(upload_path)

    assert is_valid is False
    assert message == "Uploaded file must be a CSV file."


def test_validate_uploaded_jobs_file_rejects_large_upload(tmp_path) -> None:
    upload_path = tmp_path / "jobs.csv"
    upload_path.write_bytes(b"x" * (MAX_UPLOADED_CSV_BYTES + 1))

    is_valid, message = validate_uploaded_jobs_file(upload_path)

    assert is_valid is False
    assert "2 MB" in message


def test_validate_uploaded_jobs_csv_rejects_too_many_rows() -> None:
    uploaded_df = pd.DataFrame(
        {
            "title": ["Backend Developer"] * (MAX_UPLOADED_CSV_ROWS + 1),
            "company": ["APIWorks"] * (MAX_UPLOADED_CSV_ROWS + 1),
            "location": ["Toronto ON"] * (MAX_UPLOADED_CSV_ROWS + 1),
            "description": ["Build REST APIs."] * (MAX_UPLOADED_CSV_ROWS + 1),
            "experience_level": ["Entry Level"] * (MAX_UPLOADED_CSV_ROWS + 1),
        }
    )

    is_valid, message = validate_uploaded_jobs_csv(uploaded_df)

    assert is_valid is False
    assert str(MAX_UPLOADED_CSV_ROWS) in message


def test_read_uploaded_jobs_csv_rejects_non_csv_path(tmp_path) -> None:
    upload_path = tmp_path / "jobs.txt"
    upload_path.write_text(
        "title,company,location,description,experience_level\n"
    )

    with pytest.raises(ValueError, match="CSV"):
        read_uploaded_jobs_csv(upload_path)


def test_read_uploaded_jobs_csv_rejects_bad_csv_format(tmp_path) -> None:
    bad_csv_path = tmp_path / "bad_csv_format.csv"

    bad_csv_path.write_text(
        "\n".join(
            [
                "title,company,location,description,experience_level",
                'Data Scientist,TestCo,Toronto ON,"Analyze data using Python and SQL.",Entry Level',
                'Cloud Engineer,CloudTest,Vancouver BC,"Build AWS infrastructure using AWS and Docker.",Entry Level,EXTRA_COLUMN',
                'Backend Developer,APITest,Montreal QC,"Build REST APIs using Python and PostgreSQL.",Entry Level',
            ]
        )
    )

    with pytest.raises(pd.errors.ParserError):
        read_uploaded_jobs_csv(bad_csv_path)

def test_generate_candidate_report_markdown_includes_key_sections() -> None:
    jobs_df = make_sample_jobs_df()
    current_skills = ["Python", "SQL", "Pandas"]
    target_roles = ["Data Scientist"]

    filtered_jobs = filter_jobs(
        df=jobs_df,
        target_roles=target_roles,
        location="Toronto ON",
        experience_level="Entry Level",
    )

    role_skill_weights = build_role_skill_weights(filtered_jobs)

    role_scores_df = score_roles(
        filtered_jobs,
        user_skills=current_skills,
    )

    recommended_skills_df = get_recommended_skills(
        jobs_df=filtered_jobs,
        user_skills=current_skills,
        role_skill_weights=role_skill_weights,
        top_n=10,
    )

    job_match_details_df = get_job_match_details(
        filtered_jobs=filtered_jobs,
        user_skills=current_skills,
    )

    report_markdown = generate_candidate_report_markdown(
        current_skills=current_skills,
        target_roles=target_roles,
        location="Toronto ON",
        experience_level="Entry Level",
        filtered_jobs=filtered_jobs,
        role_scores_df=role_scores_df,
        recommended_skills_df=recommended_skills_df,
        job_match_details_df=job_match_details_df,
        candidate_fit_summary={
            "summary": (
                "Your strongest fit is <strong>Data Science</strong> "
                "with a strong weighted match."
            ),
            "matched_skills": ["Python", "SQL", "Pandas"],
            "missing_skills": ["statistics"],
        },
        dataset_name="test_dataset",
        search_query="data scientist experimentation",
    )

    assert "# JobLens AI Candidate Skill-Gap Report" in report_markdown
    assert (
        "- Free-text search: data scientist experimentation"
        in report_markdown
    )
    assert "- Search mode: tfidf" in report_markdown
    assert "## Analysis Inputs" in report_markdown
    assert "## Fit Overview" in report_markdown
    assert "## Candidate Fit Summary" in report_markdown
    assert "## Recommended Skills to Learn" in report_markdown
    assert "## Role Score Breakdown" in report_markdown
    assert "## Top Matching Jobs" in report_markdown

    assert "test_dataset" in report_markdown
    assert "Data Scientist" in report_markdown
    assert "Toronto ON" in report_markdown
    assert "Entry Level" in report_markdown
    assert "Python, SQL, Pandas" in report_markdown
    assert "Data Science" in report_markdown

    assert "<strong>" not in report_markdown
    assert "</strong>" not in report_markdown


def test_generate_candidate_report_markdown_excludes_zero_score_top_jobs() -> None:
    jobs_df = make_sample_jobs_df()
    current_skills = ["PyTorch"]

    role_skill_weights = build_role_skill_weights(jobs_df)
    role_scores_df = score_roles(jobs_df, user_skills=current_skills)
    recommended_skills_df = get_recommended_skills(
        jobs_df=jobs_df,
        user_skills=current_skills,
        role_skill_weights=role_skill_weights,
        top_n=10,
    )
    job_match_details_df = get_job_match_details(
        filtered_jobs=jobs_df,
        user_skills=current_skills,
    )

    report_markdown = generate_candidate_report_markdown(
        current_skills=current_skills,
        target_roles=["Machine Learning Engineer"],
        location="Any",
        experience_level="Any",
        filtered_jobs=jobs_df,
        role_scores_df=role_scores_df,
        recommended_skills_df=recommended_skills_df,
        job_match_details_df=job_match_details_df,
        dataset_name="test_dataset",
    )

    top_jobs_section = report_markdown.split("## Top Matching Jobs", 1)[1]

    assert "Showing 1 positive skill match from 4 filtered postings." in top_jobs_section
    assert "Machine Learning Engineer" in top_jobs_section
    assert "Data Scientist" not in top_jobs_section


def test_generate_candidate_report_pdf_includes_key_sections() -> None:
    jobs_df = make_sample_jobs_df()
    current_skills = ["Python", "SQL", "Pandas"]
    target_roles = ["Data Scientist"]

    filtered_jobs = filter_jobs(
        df=jobs_df,
        target_roles=target_roles,
        location="Toronto ON",
        experience_level="Entry Level",
    )

    role_skill_weights = build_role_skill_weights(filtered_jobs)
    role_scores_df = score_roles(
        filtered_jobs,
        user_skills=current_skills,
    )
    recommended_skills_df = get_recommended_skills(
        jobs_df=filtered_jobs,
        user_skills=current_skills,
        role_skill_weights=role_skill_weights,
        top_n=10,
    )
    job_match_details_df = get_job_match_details(
        filtered_jobs=filtered_jobs,
        user_skills=current_skills,
    )

    report_pdf = generate_candidate_report_pdf(
        current_skills=current_skills,
        target_roles=target_roles,
        location="Toronto ON",
        experience_level="Entry Level",
        filtered_jobs=filtered_jobs,
        role_scores_df=role_scores_df,
        recommended_skills_df=recommended_skills_df,
        job_match_details_df=job_match_details_df,
        candidate_fit_summary={
            "summary": (
                "Your strongest fit is <strong>Data Science</strong> "
                "with a strong weighted match."
            ),
            "matched_skills": ["Python", "SQL", "Pandas"],
            "missing_skills": ["statistics"],
        },
        dataset_name="test_dataset",
    )

    assert report_pdf.startswith(b"%PDF")

    pdf_reader = PdfReader(BytesIO(report_pdf))
    pdf_text = "\n".join(
        page.extract_text() or ""
        for page in pdf_reader.pages
    )

    assert "JobLens AI Candidate Skill-Gap Report" in pdf_text
    assert "Analysis Inputs" in pdf_text
    assert "Fit Overview" in pdf_text
    assert "Candidate Fit Summary" in pdf_text
    assert "Recommended Skills to Learn" in pdf_text
    assert "Role Score Breakdown" in pdf_text
    assert "Top Matching Jobs" in pdf_text
    assert "test_dataset" in pdf_text
    assert "Data Scientist" in pdf_text


def test_generate_candidate_report_pdf_excludes_zero_score_top_jobs() -> None:
    jobs_df = make_sample_jobs_df()
    current_skills = ["PyTorch"]

    role_skill_weights = build_role_skill_weights(jobs_df)
    role_scores_df = score_roles(jobs_df, user_skills=current_skills)
    recommended_skills_df = get_recommended_skills(
        jobs_df=jobs_df,
        user_skills=current_skills,
        role_skill_weights=role_skill_weights,
        top_n=10,
    )
    job_match_details_df = get_job_match_details(
        filtered_jobs=jobs_df,
        user_skills=current_skills,
    )

    report_pdf = generate_candidate_report_pdf(
        current_skills=current_skills,
        target_roles=["Machine Learning Engineer"],
        location="Any",
        experience_level="Any",
        filtered_jobs=jobs_df,
        role_scores_df=role_scores_df,
        recommended_skills_df=recommended_skills_df,
        job_match_details_df=job_match_details_df,
        dataset_name="test_dataset",
    )

    pdf_reader = PdfReader(BytesIO(report_pdf))
    pdf_text = "\n".join(
        page.extract_text() or ""
        for page in pdf_reader.pages
    )
    top_jobs_text = pdf_text.split("Top Matching Jobs", 1)[1]

    assert "Machine Learning Engineer" in top_jobs_text
    assert "Data Scientist" not in top_jobs_text


def test_every_offered_experience_bucket_is_recognised() -> None:
    """Unknown buckets normalize to "Not specified" instead of raising.

    That silent fallback means a bucket missing from the map would discard the
    answer and flatten experience fit for every match, so the options the
    analyze form offers are asserted against the map directly.
    """
    from src.matching.experience import (
        NO_CANDIDATE_EXPERIENCE,
        normalize_candidate_experience_bucket,
    )

    offered_buckets = [
        "0-1 years",
        "1-2 years",
        "2-3 years",
        "3-4 years",
        "4-5 years",
        "5-7 years",
        "7-10 years",
        "10+ years",
    ]

    for bucket in offered_buckets:
        assert normalize_candidate_experience_bucket(bucket) == bucket

    assert normalize_candidate_experience_bucket("banana") == NO_CANDIDATE_EXPERIENCE
