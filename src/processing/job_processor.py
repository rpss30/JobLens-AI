# src/processing/job_processor.py

import re
import pandas as pd
from src.config.skills import ORDINARY_WORD_SKILLS, TECH_SKILLS

RAW_JOB_REQUIRED_COLUMNS = [
    "title",
    "company",
    "location",
    "description",
    "experience_level",
]

PROCESSED_JOB_REQUIRED_COLUMNS = [
    "title",
    "company",
    "location",
    "description",
    "experience_level",
    "clean_title",
    "clean_description",
    "extracted_skills",
    "role_category",
    "skills_text",
]

def validate_required_columns(
    df: pd.DataFrame,
    required_columns: list[str],
    schema_name: str,
) -> None:
    """Raise a clear error if a dataframe is missing required columns."""
    missing_columns = [
        column for column in required_columns if column not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"{schema_name} is missing required columns: {missing_columns}"
        )

def normalize_text(text: str) -> str:
    """Convert text to lowercase and remove extra spaces."""
    if pd.isna(text):
        return ""

    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def mentions_skill(skill: str, text: str) -> bool:
    """Say whether the text names this skill as a whole word.

    `\\b` needs a letter or digit on one side, so it can never match the end of
    "c#" or the start of ".net". Counting + and # as part of a word fixes that
    and stops "c" being found inside "c++".

    Pass the text with its original capitals: they are what tells a skill such
    as Swift from the ordinary word.
    """
    tool_name = ORDINARY_WORD_SKILLS.get(skill.lower())
    # "-to-" keeps "Go-to-Market" from counting as the language.
    pattern = (
        rf"(?<![\w+#]){re.escape(tool_name or skill)}(?![\w+#]|-to-)"
    )
    flags = 0 if tool_name else re.IGNORECASE
    return re.search(pattern, text, flags) is not None


def extract_skills(description: str) -> list[str]:
    """Extract known technical skills from a job description."""
    if pd.isna(description):
        return []

    description = re.sub(r"\s+", " ", description)
    found_skills = []

    for skill in TECH_SKILLS:
        if mentions_skill(skill, description):
            found_skills.append(skill)

    return found_skills


# One of these anywhere in a title makes it a tech job, and says which kind.
# Checked in order, so "AI Software Developer" is software before it is AI.
TECH_TITLE_TERMS = {
    "Software Engineering": [
        "software", "developer", "programmer", "backend", "back end",
        "frontend", "front end", "full stack", "fullstack", "mobile", "ios",
        "android", "firmware", "embedded", "cybersecurity", "cyber security",
        "security engineer", "application engineer", "compiler", "python", "java",
    ],
    "AI/ML": [
        "ai", "ml", "artificial intelligence", "machine learning",
        "deep learning", "computer vision", "nlp", "llm", "applied scientist",
    ],
    "Data Science": ["data scientist", "data science"],
    "Analytics": [
        "data analyst", "data analytics", "product analyst", "business intelligence",
    ],
    "Data Engineering": ["data", "database", "analytics engineer"],
    "Cloud/AWS": [
        "cloud", "aws", "devops", "sre", "site reliability", "infrastructure",
        "platform",
    ],
}


def get_tech_role_from_title(title: str) -> str:
    """Return the role a title's tech terms point to, or an empty string.

    Whole words only, or "ai" would be found inside "email". Punctuation is
    read as a space, so "back-end" and "back end" are the same term.
    """
    words = re.sub(r"[^a-z0-9]+", " ", str(title).lower())

    for role_category, terms in TECH_TITLE_TERMS.items():
        if any(re.search(rf"\b{term}s?\b", words) for term in terms):
            return role_category

    return ""


def categorize_role(title: str, description: str) -> str:
    """Assign a role category using title first, then description."""
    title_text = normalize_text(title)
    full_text = normalize_text(title + " " + description)

    # Title-based rules first because they are more reliable.
    if any(
        word in title_text
        for word in [
            "machine learning",
            "ml engineer",
            "ml platform",
            "ai engineer",
            "applied scientist",
        ]
    ):
        return "AI/ML"

    if "data scientist" in title_text:
        return "Data Science"

    if any(
        word in title_text
        for word in [
            "data engineer",
            "analytics engineer",
            "data platform engineer",
        ]
    ):
        return "Data Engineering"

    if any(
        word in title_text
        for word in [
            "cloud engineer",
            "aws cloud",
            "devops",
            "platform engineer",
            "cloud developer",
            "site reliability engineer",
            "infrastructure engineer",
        ]
    ):
        return "Cloud/AWS"

    if any(
        word in title_text
        for word in [
            "backend developer",
            "backend engineer",
            "software engineer",
            "full stack developer",
            "full stack engineer",
            "developer",
        ]
    ):
        return "Software Engineering"

    if "data science" not in title_text and any(
        word in title_text
        for word in ["analyst", "business intelligence", "product analyst"]
    ):
        return "Analytics"

    tech_role = get_tech_role_from_title(title)

    if tech_role:
        return tech_role

    # Fallback description-based rules.
    if any(word in full_text for word in ["machine learning", "pytorch", "tensorflow", "nlp", "embeddings"]):
        return "AI/ML"

    if any(word in full_text for word in ["data scientist", "statistics", "scikit-learn"]):
        return "Data Science"

    if any(word in full_text for word in ["data engineer", "etl", "spark", "airflow", "data warehouse"]):
        return "Data Engineering"

    if any(word in full_text for word in ["cloud", "aws", "lambda", "ec2", "s3", "terraform"]):
        return "Cloud/AWS"

    if any(word in full_text for word in ["backend", "software engineer", "rest api", "java", "node"]):
        return "Software Engineering"

    if any(word in full_text for word in ["analyst", "tableau", "power bi", "dashboard", "business"]):
        return "Analytics"

    return "Other"


def process_jobs(input_path: str, output_path: str) -> pd.DataFrame:
    """Load raw jobs, extract skills/categories, validate schema, and save processed data."""
    df = pd.read_csv(input_path)

    validate_required_columns(
        df=df,
        required_columns=RAW_JOB_REQUIRED_COLUMNS,
        schema_name="Raw jobs dataframe",
    )

    df["clean_title"] = df["title"].apply(normalize_text)
    df["clean_description"] = df["description"].apply(normalize_text)

    df["extracted_skills"] = df["description"].apply(extract_skills)
    df["role_category"] = df.apply(
        lambda row: categorize_role(row["title"], row["description"]),
        axis=1,
    )

    # Save list column as comma-separated text for CSV output.
    df["skills_text"] = df["extracted_skills"].apply(lambda skills: ", ".join(skills))

    validate_required_columns(
        df=df,
        required_columns=PROCESSED_JOB_REQUIRED_COLUMNS,
        schema_name="Processed jobs dataframe",
    )

    df.to_csv(output_path, index=False)
    return df


if __name__ == "__main__":
    processed_df = process_jobs(
        input_path="data/raw/sample_jobs.csv",
        output_path="data/processed/processed_jobs.csv",
    )

    print(processed_df[["title", "role_category", "skills_text"]])
