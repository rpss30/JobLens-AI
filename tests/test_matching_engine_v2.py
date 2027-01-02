import pandas as pd

from src.analysis.job_services import (
    CANADA_JOBS_SNAPSHOT_PATH,
    filter_jobs,
    load_processed_jobs_from_csv,
)
from src.matching.match_engine import (
    build_skill_match_map,
    get_skill_similarity,
    score_skill_set,
    score_roles,
    select_best_role_row,
)
from src.matching import skill_requirements
from src.matching.skill_requirements import classify_job_skill_requirements


SOFTWARE_TARGET_ROLES = [
    "Backend Developer",
    "Backend Engineer",
    "Software Engineer",
    "Full Stack Developer",
]


def make_job(
    title: str,
    role_category: str,
    skills: list[str],
) -> dict:
    return {
        "title": title,
        "company": "TestCo",
        "location": "Remote, Canada",
        "experience_level": "Any",
        "role_category": role_category,
        "extracted_skills": skills,
        "skills_text": ", ".join(skills),
    }


def test_skill_similarity_recognizes_variants_without_conflating_languages() -> None:
    assert get_skill_similarity("Node.js", "nodejs") == 1.0
    assert get_skill_similarity("REST APIs", "REST") >= 0.75
    assert get_skill_similarity("PostgreSQL", "SQL") >= 0.60
    assert get_skill_similarity("Mongo", "MongoDB") >= 0.60
    assert get_skill_similarity("Go", "Golang") == 1.0
    assert get_skill_similarity("Kubernetes", "k8s") == 1.0
    assert get_skill_similarity("JavaScript", "JS") == 1.0
    assert get_skill_similarity("AWS", "Amazon Web Services") == 1.0
    assert get_skill_similarity("Java", "JavaScript") < 0.60

    corpus_match_map = build_skill_match_map(
        user_skills=["Java", "Mongo", "Golang", "k8s", "Amazon Web Services"],
        required_skills=[
            "AWS",
            "Go",
            "Java",
            "JavaScript",
            "Kubernetes",
            "MongoDB",
            "Python",
            "TypeScript",
        ],
    )

    assert corpus_match_map["aws"][0] == 1.0
    assert corpus_match_map["go"][0] == 1.0
    assert corpus_match_map["java"][0] == 1.0
    assert corpus_match_map["javascript"][0] == 0.0
    assert corpus_match_map["kubernetes"][0] == 1.0
    assert corpus_match_map["mongodb"][0] >= 0.60


def test_role_fit_uses_representative_jobs_instead_of_the_full_skill_union() -> None:
    jobs_df = pd.DataFrame(
        [
            make_job(
                "Backend Engineer",
                "Software Engineering",
                ["Python", "SQL", "Docker"],
            ),
            make_job(
                "Frontend Engineer",
                "Software Engineering",
                ["JavaScript", "React", "CSS"],
            ),
            make_job(
                "Systems Engineer",
                "Software Engineering",
                ["C++", "Linux", "Networking"],
            ),
            make_job(
                "Application Engineer",
                "Software Engineering",
                ["Java", "Spring", "Kubernetes"],
            ),
        ]
    )

    role_scores_df = score_roles(
        jobs_df,
        user_skills=["Python", "SQL", "Docker"],
    )

    software_row = role_scores_df.iloc[0]

    assert software_row["weighted_match_score"] == 100.0
    assert software_row["representative_job_count"] == 1
    assert software_row["sample_size"] == 4


def test_preferred_skills_have_reduced_match_weight() -> None:
    skill_match_map = build_skill_match_map(
        user_skills=["Python"],
        required_skills=["Python", "Docker"],
    )

    score = score_skill_set(
        required_skills=["Python", "Docker"],
        role_category="Software Engineering",
        role_skill_weights={},
        skill_match_map=skill_match_map,
        skill_requirement_map={
            "python": "required",
            "docker": "preferred",
        },
    )

    assert score["weighted_match_score"] == 66.67
    assert score["matched_required_skills"] == ["python"]
    assert score["missing_preferred_skills"] == ["docker"]
    assert score["preferred_skill_coverage"] == 0.0


def test_skill_requirement_classifier_uses_nearest_context() -> None:
    description = (
        "Required qualifications include Python and SQL. "
        "Nice to have: Docker and Kubernetes."
    )

    requirement_map = classify_job_skill_requirements(
        ["Python", "SQL", "Docker", "Kubernetes"],
        description,
    )

    assert requirement_map["python"] == "required"
    assert requirement_map["sql"] == "required"
    assert requirement_map["docker"] == "preferred"
    assert requirement_map["kubernetes"] == "preferred"


def test_job_description_is_cleaned_once_however_many_skills_it_lists(
    monkeypatch,
) -> None:
    """Cleaning it again for every skill made one analysis take 20 seconds."""
    sentence = "Python is required for this one-off reuse check"
    description = f"{sentence}. Docker is a bonus. SQL is a must have"
    cleaned = []
    original = skill_requirements.normalize_skill_text

    def record(text: str) -> str:
        cleaned.append(text)
        return original(text)

    monkeypatch.setattr(skill_requirements, "normalize_skill_text", record)

    for _ in range(2):
        requirement_map = classify_job_skill_requirements(
            ["Python", "Docker", "SQL"], description
        )

    assert requirement_map == {
        "python": "required",
        "docker": "preferred",
        "sql": "required",
    }
    assert cleaned.count(sentence) == 1


def test_repeat_analysis_reuses_the_answer_for_a_posting(monkeypatch) -> None:
    description = "Python is required for this one-off repeat check"
    first = classify_job_skill_requirements(["Python"], description)

    def fail(*args) -> None:
        raise AssertionError("the answer was worked out again")

    monkeypatch.setattr(skill_requirements, "_nearest_cue_distance", fail)

    assert classify_job_skill_requirements(["Python"], description) == first


def test_changed_job_description_gets_a_fresh_answer() -> None:
    assert classify_job_skill_requirements(["Python"], "Python is required") == {
        "python": "required"
    }
    assert classify_job_skill_requirements(["Python"], "Python is a bonus") == {
        "python": "preferred"
    }


def test_limited_sample_role_cannot_outrank_supported_role_for_headline() -> None:
    role_scores_df = pd.DataFrame(
        [
            {
                "role_category": "Cloud/AWS",
                "weighted_match_score": 100.0,
                "sample_size": 1,
                "headline_eligible": False,
            },
            {
                "role_category": "Software Engineering",
                "weighted_match_score": 45.0,
                "sample_size": 8,
                "headline_eligible": True,
            },
        ]
    )

    best_role_row = select_best_role_row(role_scores_df)

    assert best_role_row["role_category"] == "Software Engineering"


def test_canada_software_fit_is_monotonic_and_stable_when_linux_is_added() -> None:
    jobs_df = load_processed_jobs_from_csv(CANADA_JOBS_SNAPSHOT_PATH)
    filtered_jobs_df = filter_jobs(
        df=jobs_df,
        target_roles=SOFTWARE_TARGET_ROLES,
        location="Any",
        experience_level="Any",
    )

    base_skills = ["Python", "REST APIs", "PostgreSQL", "Docker", "AWS"]
    expanded_skills = [
        *base_skills,
        "Java",
        "C#",
        "SQL",
        "Node.js",
    ]
    linux_skills = [*expanded_skills, "Linux"]

    base_scores = score_roles(filtered_jobs_df, base_skills)
    expanded_scores = score_roles(filtered_jobs_df, expanded_skills)
    linux_scores = score_roles(filtered_jobs_df, linux_skills)

    base_best = select_best_role_row(base_scores)
    expanded_best = select_best_role_row(expanded_scores)
    linux_best = select_best_role_row(linux_scores)

    assert base_best["role_category"] == "Software Engineering"
    assert expanded_best["role_category"] == "Software Engineering"
    assert linux_best["role_category"] == "Software Engineering"

    # Monotonic and stable, which is what this case is named for. How large
    # the lift is depends on which postings the weekly refresh happened to
    # collect, so the size of it is pinned in the case below against a
    # dataset that does not move.
    assert expanded_best["weighted_match_score"] > base_best["weighted_match_score"]
    assert linux_best["weighted_match_score"] >= expanded_best["weighted_match_score"]


def test_adding_skills_a_role_asks_for_lifts_the_fit_substantially() -> None:
    """Adding four of a role's skills has to move the score, not nudge it.

    This guarded against a scoring change that leaves extra skills barely
    counting. It used to read the committed snapshot and require a lift of
    at least 10 points, which held until a refresh collected a different mix
    of postings and the same honest behaviour produced 5.8. The postings are
    staged here so the margin means something.
    """
    jobs_df = pd.DataFrame(
        [
            make_job(
                "Backend Engineer",
                "Software Engineering",
                ["Python", "Java", "SQL", "Node.js"],
            ),
            make_job(
                "Full Stack Developer",
                "Software Engineering",
                ["Java", "Node.js", "SQL", "Docker"],
            ),
            make_job(
                "Software Engineer",
                "Software Engineering",
                ["Python", "Java", "C#", "SQL"],
            ),
        ]
    )

    base_skills = ["Python", "Docker"]
    expanded_skills = [*base_skills, "Java", "C#", "SQL", "Node.js"]

    base_best = select_best_role_row(score_roles(jobs_df, base_skills))
    expanded_best = select_best_role_row(score_roles(jobs_df, expanded_skills))

    lift = expanded_best["weighted_match_score"] - base_best["weighted_match_score"]

    assert expanded_best["role_category"] == "Software Engineering"
    assert lift >= 10


def test_skill_requirement_summary_hedges_when_postings_are_unreadable() -> None:
    """The classifier finds no cue words far more often than it finds them.

    Reporting "required" off one readable posting out of five would dress a
    guess up as a finding, so the rollup only commits when the classified
    mentions agree and outnumber the unreadable ones.
    """
    from src.matching.skill_requirements import summarize_skill_requirement

    clearly_required = summarize_skill_requirement(
        "python",
        ["Requirements: strong experience with Python.", "You must have Python."],
    )
    split = summarize_skill_requirement(
        "python",
        ["Requirements: Python.", "Python is a plus."],
    )
    unreadable = summarize_skill_requirement(
        "python",
        ["We use Python here.", "Python codebase.", "Python throughout."],
    )

    assert clearly_required["requirement_signal"] == "required"
    assert clearly_required["required_count"] == 2
    assert split["requirement_signal"] == "mixed"
    assert unreadable["requirement_signal"] == "unclear"
    assert unreadable["unclear_count"] == 3
    assert summarize_skill_requirement("python", [])["requirement_signal"] == "unclear"
