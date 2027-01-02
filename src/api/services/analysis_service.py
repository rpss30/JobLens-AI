from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

from src.analysis.companies import company_domain
from src.api.errors import ApiError
from src.api.schemas import AnalyzeRequest, AnalyzeResponse, UnreadableJob
from src.analysis.job_services import (
    CANADA_JOBS_SNAPSHOT_PATH,
    EARLY_CAREER_GLOBAL_PATH,
    EARLY_CAREER_LISTING_PATH,
    filter_jobs,
    get_job_match_details,
    get_positive_job_matches,
    get_recommended_skills,
    prepare_processed_jobs_for_dashboard,
)
from src.database import repository as database_repository
from src.matching.match_engine import (
    build_role_skill_weights,
    score_roles,
    select_best_role_row,
)
from src.processing.job_processor import normalize_text, process_jobs
from src.resume.resume_analyzer import analyze_resume_against_jobs


RAW_DATA_PATH = "data/raw/sample_jobs.csv"
PROCESSED_DATA_PATH = "data/processed/processed_jobs.csv"
LOCAL_SAMPLE_DATASET_NAME = "local_sample"
CANADA_SNAPSHOT_DATASET_NAME = "canada_snapshot"
EARLY_CAREER_GLOBAL_DATASET_NAME = "early_career_global"


def clean_optional_text(value: object) -> str:
    """Return a trimmed string for optional posting metadata, or an empty string."""
    if value is None:
        return ""

    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass

    cleaned_value = str(value).strip()

    return "" if cleaned_value.lower() == "nan" else cleaned_value


@lru_cache(maxsize=1)
def load_api_jobs() -> pd.DataFrame:
    """Load the local sample JobLens dataset for API analysis."""
    jobs_df = process_jobs(
        input_path=RAW_DATA_PATH,
        output_path=PROCESSED_DATA_PATH,
    )

    return prepare_processed_jobs_for_dashboard(jobs_df)


@lru_cache(maxsize=1)
def load_canada_snapshot_jobs() -> pd.DataFrame:
    """Load the bundled Canada jobs snapshot for API analysis."""
    snapshot_path = Path(CANADA_JOBS_SNAPSHOT_PATH)

    if not snapshot_path.exists():
        return pd.DataFrame()

    return prepare_processed_jobs_for_dashboard(pd.read_csv(snapshot_path))


@lru_cache(maxsize=1)
def load_early_career_global_jobs() -> pd.DataFrame:
    """Load the bundled global early-career jobs dataset for API analysis."""
    snapshot_path = Path(EARLY_CAREER_GLOBAL_PATH)

    if not snapshot_path.exists():
        return pd.DataFrame()

    return prepare_processed_jobs_for_dashboard(pd.read_csv(snapshot_path))


@lru_cache(maxsize=1)
def load_unreadable_early_career_jobs() -> pd.DataFrame:
    """Return the postings that were found this week but could not be read.

    The weekly refresh saves every posting it finds, then builds the dataset
    from those whose description it could open. The difference is this list.
    """
    listing_path = Path(EARLY_CAREER_LISTING_PATH)

    if not listing_path.exists():
        return pd.DataFrame()

    listing_df = pd.read_csv(listing_path)
    readable_df = load_early_career_global_jobs()

    if readable_df.empty:
        return pd.DataFrame()

    # The same opening is often listed twice under different links.
    opening = ["title", "company", "location"]
    readable_openings = pd.MultiIndex.from_frame(readable_df[opening])

    unreadable_df = listing_df[
        ~listing_df["job_id"].isin(readable_df["job_id"])
        & ~pd.MultiIndex.from_frame(listing_df[opening]).isin(readable_openings)
        # The link is all these offer, so it has to be a web address.
        & listing_df["source_url"].astype(str).str.startswith(("http://", "https://"))
    ].drop_duplicates(subset=opening)
    unreadable_df["clean_title"] = unreadable_df["title"].apply(normalize_text)
    # What stands in for the description, so no filter can search it.
    unreadable_df["skills_text"] = ""
    unreadable_df["clean_description"] = ""

    return unreadable_df.sort_values(
        "date_posted", ascending=False, kind="stable", na_position="last"
    )


def find_unreadable_jobs(request: AnalyzeRequest, dataset_name: str) -> list[dict]:
    """List unread postings that pass the same filters as the ranked ones.

    They are kept out of every score: with no description there are no skills
    to compare, so any number beside them would be made up.
    """
    if dataset_name != EARLY_CAREER_GLOBAL_DATASET_NAME:
        return []

    unreadable_df = load_unreadable_early_career_jobs()

    if unreadable_df.empty:
        return []

    matching_df = filter_jobs(
        df=unreadable_df,
        target_roles=request.target_roles,
        location=request.location,
        experience_level=request.experience_level,
    )

    return [
        {
            "job_id": str(row["job_id"]),
            "title": str(row["title"]),
            "company": str(row["company"]),
            "company_domain": company_domain(
                str(row["company"]), [row["source_url"]]
            ),
            "location": clean_optional_text(row["location"]),
            "role_category": str(row["role_category"]),
            "date_posted": clean_optional_text(row["date_posted"]),
            "source_url": str(row["source_url"]),
        }
        for _, row in matching_df.iterrows()
    ]


LOCAL_DATASET_LOADERS = {
    LOCAL_SAMPLE_DATASET_NAME: load_api_jobs,
    CANADA_SNAPSHOT_DATASET_NAME: load_canada_snapshot_jobs,
    EARLY_CAREER_GLOBAL_DATASET_NAME: load_early_career_global_jobs,
}


def load_jobs_for_analysis(dataset_name: str | None) -> tuple[str, pd.DataFrame]:
    if not dataset_name:
        return LOCAL_SAMPLE_DATASET_NAME, load_api_jobs()

    local_dataset_loader = LOCAL_DATASET_LOADERS.get(dataset_name)

    if local_dataset_loader is not None:
        local_jobs_df = local_dataset_loader()

        if local_jobs_df.empty:
            raise ApiError(
                status_code=404,
                detail=(
                    f"Dataset '{dataset_name}' is not available on this deployment."
                ),
            )

        return dataset_name, local_jobs_df

    if not database_repository.check_database_connection():
        raise ApiError(
            status_code=503,
            detail="PostgreSQL is unavailable, so database datasets cannot be loaded.",
        )

    try:
        jobs_df = database_repository.load_processed_jobs_dataframe(
            dataset_name=dataset_name
        )
    except Exception as error:
        raise ApiError(
            status_code=500,
            detail=f"Could not load dataset '{dataset_name}' from PostgreSQL.",
        ) from error

    if jobs_df.empty:
        raise ApiError(
            status_code=404,
            detail=f"Dataset '{dataset_name}' was not found or contains no processed jobs.",
        )

    return dataset_name, prepare_processed_jobs_for_dashboard(jobs_df)


def get_top_insights(
    role_scores_df: pd.DataFrame,
    recommended_skills_df: pd.DataFrame,
    filtered_jobs_df: pd.DataFrame,
) -> tuple[str, float, str, int]:
    if role_scores_df.empty:
        return "No match", 0.0, "No skill gap", 0

    best_role_row = select_best_role_row(role_scores_df)

    best_role = str(best_role_row["role_category"])
    best_score = float(best_role_row["weighted_match_score"])

    if best_score <= 0:
        total_possible_weight = int(best_role_row.get("total_possible_weight", 0))
        best_role = (
            "No skill overlap"
            if total_possible_weight > 0
            else "Insufficient skill data"
        )

    missing_skills = best_role_row.get("missing_skills", [])

    if isinstance(missing_skills, list) and missing_skills:
        top_missing_skill = str(missing_skills[0])
    elif not recommended_skills_df.empty:
        top_missing_skill = str(recommended_skills_df.iloc[0]["skill"])
    else:
        top_missing_skill = "No major gaps"

    jobs_analyzed = len(filtered_jobs_df)

    return best_role, best_score, top_missing_skill, jobs_analyzed


def choose_top_missing_skill(
    *,
    best_role: str,
    fallback_skill: str,
    recommended_skills_by_role: dict[str, pd.DataFrame],
) -> str:
    """Return the skill gap led by the same role-specific chart as the UI."""
    best_role_frame = recommended_skills_by_role.get(best_role)

    if (
        best_role_frame is not None
        and not best_role_frame.empty
        and "skill" in best_role_frame.columns
    ):
        return str(best_role_frame.iloc[0]["skill"])

    return fallback_skill


def recommended_skills_per_role(
    *,
    filtered_jobs: pd.DataFrame,
    analysis_skills: list[str],
    role_skill_weights: dict,
    top_n: int,
) -> dict[str, pd.DataFrame]:
    """Rank the skills worth learning next within each role category.

    The weights are the ones built from the whole analysis, so a category is
    ranked on the same footing as the flat list; only the postings counted
    against it change.
    """
    if filtered_jobs.empty or "role_category" not in filtered_jobs.columns:
        return {}

    recommendations: dict[str, pd.DataFrame] = {}

    for role_category, role_jobs in filtered_jobs.groupby("role_category"):
        category_name = str(role_category)

        if not category_name:
            continue

        recommendations[category_name] = get_recommended_skills(
            jobs_df=role_jobs,
            user_skills=analysis_skills,
            role_skill_weights=role_skill_weights,
            top_n=top_n,
        )

    return recommendations


@dataclass
class AnalysisFrames:
    """Computed analysis results shared by the analyze and report endpoints."""

    dataset_name: str
    filtered_jobs: pd.DataFrame
    analysis_skills: list[str]
    role_scores_df: pd.DataFrame
    recommended_skills_df: pd.DataFrame
    # The same recommendation, run again over each role category on its own.
    recommended_skills_by_role: dict[str, pd.DataFrame]
    resume_analysis: dict | None


def compute_analysis_frames(request: AnalyzeRequest) -> AnalysisFrames:
    """Load, filter, and score a dataset for one candidate analysis request."""
    dataset_name, jobs_df = load_jobs_for_analysis(request.dataset_name)

    filtered_jobs = filter_jobs(
        df=jobs_df,
        target_roles=request.target_roles,
        location=request.location,
        experience_level=request.experience_level,
        search_query=request.search_query,
        search_mode=request.search_mode,
    )

    if filtered_jobs.empty:
        raise ApiError(
            status_code=404,
            detail=(
                "No jobs match the filters for this analysis. Try a "
                "different location, or a dataset with more postings."
            ),
        )

    resume_analysis = None
    analysis_skills = list(request.current_skills)

    if request.resume_text.strip():
        resume_analysis = analyze_resume_against_jobs(
            jobs_df=filtered_jobs,
            resume_text=request.resume_text,
            current_skills=request.current_skills,
            target_roles=request.target_roles,
        )
        analysis_skills = list(resume_analysis["combined_skills"])

    role_skill_weights = build_role_skill_weights(filtered_jobs)

    return AnalysisFrames(
        dataset_name=dataset_name,
        filtered_jobs=filtered_jobs,
        analysis_skills=analysis_skills,
        role_scores_df=score_roles(filtered_jobs, analysis_skills),
        recommended_skills_df=get_recommended_skills(
            jobs_df=filtered_jobs,
            user_skills=analysis_skills,
            role_skill_weights=role_skill_weights,
            top_n=request.top_skills,
        ),
        recommended_skills_by_role=recommended_skills_per_role(
            filtered_jobs=filtered_jobs,
            analysis_skills=analysis_skills,
            role_skill_weights=role_skill_weights,
            top_n=request.top_skills,
        ),
        resume_analysis=resume_analysis,
    )


def build_analyze_response(
    *,
    frames: AnalysisFrames,
    top_skills: int,
    top_jobs: int,
    candidate_experience: str = "Not specified",
) -> AnalyzeResponse:
    dataset_name = frames.dataset_name
    filtered_jobs = frames.filtered_jobs
    analysis_skills = frames.analysis_skills
    role_scores_df = frames.role_scores_df
    recommended_skills_df = frames.recommended_skills_df
    resume_analysis = frames.resume_analysis

    job_match_details_df = get_job_match_details(
        filtered_jobs=filtered_jobs,
        user_skills=analysis_skills,
        candidate_experience=candidate_experience,
    )
    positive_job_matches_df = get_positive_job_matches(job_match_details_df)

    best_role, best_score, top_missing_skill, jobs_analyzed = get_top_insights(
        role_scores_df=role_scores_df,
        recommended_skills_df=recommended_skills_df,
        filtered_jobs_df=filtered_jobs,
    )
    top_missing_skill = choose_top_missing_skill(
        best_role=best_role,
        fallback_skill=top_missing_skill,
        recommended_skills_by_role=frames.recommended_skills_by_role,
    )

    def build_recommended_skills(frame: pd.DataFrame) -> list[dict]:
        return [
            {
                "skill": str(row["skill"]),
                "score": float(row["score"]),
                "job_count": int(row["job_count"]),
                "avg_weight": float(row["avg_weight"]),
            }
            for _, row in frame.head(top_skills).iterrows()
        ]

    recommended_skills = build_recommended_skills(recommended_skills_df)

    # Ordered the way the role fit panel ranks its bars, so the tabs above
    # the table read in the same order as the roles beside them.
    role_match_scores = {
        str(row["role_category"]): float(row["weighted_match_score"])
        for _, row in role_scores_df.iterrows()
    }
    recommended_skills_by_role = [
        {
            "role_category": role_category,
            "job_count": int(
                (filtered_jobs["role_category"] == role_category).sum()
            ),
            "skills": build_recommended_skills(frame),
        }
        for role_category, frame in sorted(
            frames.recommended_skills_by_role.items(),
            key=lambda item: role_match_scores.get(item[0], 0.0),
            reverse=True,
        )
    ]

    role_scores = [
        {
            "role_category": str(row["role_category"]),
            "sample_size": int(row["sample_size"]),
            "weighted_match_score": float(row["weighted_match_score"]),
            "unweighted_match_score": float(row["unweighted_match_score"]),
            "matched_weight": float(row["matched_weight"]),
            "total_possible_weight": float(row["total_possible_weight"]),
            "matched_skills": list(row["matched_skills"]),
            "related_skills": list(row["related_skills"]),
            "missing_skills": list(row["missing_skills"]),
            "representative_job_count": int(row["representative_job_count"]),
            "sample_confidence": str(row["sample_confidence"]),
            "headline_eligible": bool(row["headline_eligible"]),
        }
        for _, row in role_scores_df.iterrows()
    ]

    top_matching_jobs = [
        {
            "job_id": clean_optional_text(row.get("job_id", "")),
            "title": str(row["title"]),
            "company": str(row["company"]),
            "company_domain": company_domain(
                str(row["company"]),
                [row.get("source_url", "")],
            ),
            "location": str(row["location"]),
            "locations": list(row.get("locations", []) or []),
            "experience_level": str(row["experience_level"]),
            "role_category": str(row["role_category"]),
            "date_posted": clean_optional_text(row.get("date_posted", "")),
            "source": clean_optional_text(row.get("source", "")),
            "source_url": clean_optional_text(row.get("source_url", "")),
            "search_relevance": float(row["search_relevance"]),
            "semantic_relevance": float(row.get("semantic_relevance", 0.0)),
            "tfidf_relevance": float(row.get("tfidf_relevance", 0.0)),
            "search_mode": str(row.get("search_mode", "tfidf")),
            "job_match_score": float(row["job_match_score"]),
            "skill_match_score": float(row["skill_match_score"]),
            "candidate_experience": str(row["candidate_experience"]),
            "required_experience": str(row["required_experience"]),
            "required_experience_years": (
                None
                if pd.isna(row["required_experience_years"])
                else int(row["required_experience_years"])
            ),
            "experience_requirement_source": str(
                row["experience_requirement_source"]
            ),
            "experience_fit": str(row["experience_fit"]),
            "experience_fit_score": (
                None
                if pd.isna(row["experience_fit_score"])
                else float(row["experience_fit_score"])
            ),
            "matched_skills_count": int(row["matched_skills_count"]),
            "related_skills_count": int(row["related_skills_count"]),
            "missing_skills_count": int(row["missing_skills_count"]),
            "matched_skills_preview": str(row["matched_skills_preview"]),
            "related_skills_preview": str(row["related_skills_preview"]),
            "missing_skills_preview": str(row["missing_skills_preview"]),
            "matched_skills": list(row["matched_skills"]),
            "missing_skills": list(row["missing_skills"]),
            "matched_required_skills": list(row["matched_required_skills"]),
            "missing_required_skills": list(row["missing_required_skills"]),
            "matched_preferred_skills": list(row["matched_preferred_skills"]),
            "missing_preferred_skills": list(row["missing_preferred_skills"]),
            "preferred_skill_coverage": (
                None
                if pd.isna(row["preferred_skill_coverage"])
                else float(row["preferred_skill_coverage"])
            ),
        }
        for _, row in positive_job_matches_df.head(top_jobs).iterrows()
    ]

    return AnalyzeResponse(
        dataset_name=dataset_name,
        best_role=best_role,
        weighted_match_score=best_score,
        top_missing_skill=top_missing_skill,
        jobs_analyzed=jobs_analyzed,
        recommended_skills=recommended_skills,
        recommended_skills_by_role=recommended_skills_by_role,
        role_scores=role_scores,
        top_matching_jobs=top_matching_jobs,
        resume_analysis=resume_analysis,
    )


def analyze_jobs(request: AnalyzeRequest) -> AnalyzeResponse:
    frames = compute_analysis_frames(request)
    response = build_analyze_response(
        frames=frames,
        top_skills=request.top_skills,
        top_jobs=request.top_jobs,
        candidate_experience=request.candidate_experience,
    )
    response.unreadable_jobs = [
        UnreadableJob(**job)
        for job in find_unreadable_jobs(request, frames.dataset_name)
    ]

    return response
