from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_security_environment_template_lists_runtime_controls() -> None:
    env_template = (PROJECT_ROOT / ".env.example").read_text()

    expected_variables = [
        "JOBLENS_CORS_ORIGINS=",
        "JOBLENS_RATE_LIMIT_ENABLED=",
        "JOBLENS_ANALYZE_RATE_LIMIT=",
        "JOBLENS_RATE_LIMIT_WINDOW_SECONDS=",
        "DJANGO_SECRET_KEY=",
        "DJANGO_ALLOWED_HOSTS=",
        "DJANGO_SESSION_COOKIE_SECURE=",
        "DJANGO_CSRF_COOKIE_SECURE=",
    ]

    for variable in expected_variables:
        assert variable in env_template
