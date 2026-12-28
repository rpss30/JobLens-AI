import json

import requests

from src.ingestion.job_page_hydrator import (
    JobPageHydrationResult,
    extract_visible_job_text,
    hydrate_job_page,
)


def test_extract_visible_job_text_skips_script_style_and_navigation() -> None:
    html = """
    <html>
      <head><title>Hidden title</title></head>
      <body>
        <nav>Navigation should disappear</nav>
        <script>const secret = "python";</script>
        <style>.hidden { color: red; }</style>
        <main>
          <h1>Software Engineer New Grad</h1>
          <p>Build APIs with Python and SQL.</p>
          <ul><li>Work with Docker.</li></ul>
        </main>
      </body>
    </html>
    """

    text = extract_visible_job_text(html)

    assert "Software Engineer New Grad" in text
    assert "Build APIs with Python and SQL." in text
    assert "Work with Docker." in text
    assert "Navigation should disappear" not in text
    assert "secret" not in text
    assert ".hidden" not in text


def test_hydrate_job_page_returns_fallback_for_short_static_text(monkeypatch) -> None:
    class FakeResponse:
        status_code = 200
        text = "<html><body><p>Enable JavaScript.</p></body></html>"

        def raise_for_status(self) -> None:
            return None

    monkeypatch.setattr(
        requests,
        "get",
        lambda *args, **kwargs: FakeResponse(),
    )

    result = hydrate_job_page(
        "https://example.com/job",
        min_text_chars=50,
    )

    assert isinstance(result, JobPageHydrationResult)
    assert result.provider == "source_index_fallback"
    assert result.status_code == 200
    assert "not expose enough static job text" in result.error


def test_identify_ats_posting_reads_the_boards_with_an_api() -> None:
    from src.ingestion.job_page_hydrator import identify_ats_posting

    assert identify_ats_posting(
        "https://job-boards.greenhouse.io/novabio/jobs/4562784009?utm_source=Simplify"
    ) == ("greenhouse", "novabio", "4562784009")
    # The older Greenhouse host is still in circulation on the index.
    assert identify_ats_posting("https://boards.greenhouse.io/acme/jobs/123") == (
        "greenhouse",
        "acme",
        "123",
    )
    assert identify_ats_posting(
        "https://jobs.lever.co/steerbridge/1dc234b6-6fc2/apply?ref=x"
    ) == ("lever", "steerbridge", "1dc234b6-6fc2")
    assert identify_ats_posting(
        "https://jobs.ashbyhq.com/hedge/de6b724a/application?embed=true"
    ) == ("ashby", "hedge", "de6b724a")

    # Boards that render in the browser have no API here, so they stay on the
    # scraping path rather than being claimed and failed.
    assert identify_ats_posting(
        "https://acme.wd1.myworkdayjobs.com/en-US/careers/job/Engineer_R-1"
    ) is None
    assert identify_ats_posting("") is None


def test_hydrate_job_page_prefers_the_board_api_over_scraping(monkeypatch) -> None:
    """A board that publishes an API is read, not scraped.

    Scraping these returned the rendered shell rather than the posting, which
    is why 179 of 298 postings in the early-career dataset held a placeholder
    where a description belonged.
    """
    import src.ingestion.job_page_hydrator as hydrator

    hydrator.reset_board_cache()

    def fail_if_scraped(*args, **kwargs):
        raise AssertionError("the board API should have answered first")

    monkeypatch.setattr(requests, "get", fail_if_scraped)
    monkeypatch.setattr(
        hydrator,
        "_load_board_descriptions",
        lambda board, company_slug: {"4562784009": "Build services with Python. " * 40},
    )

    result = hydrate_job_page(
        "https://job-boards.greenhouse.io/novabio/jobs/4562784009"
    )

    assert result.provider == "greenhouse_api"
    assert "Build services with Python." in result.description
    assert not result.error


def test_hydrate_job_page_falls_back_to_scraping_when_the_board_has_nothing(
    monkeypatch,
) -> None:
    import src.ingestion.job_page_hydrator as hydrator

    hydrator.reset_board_cache()

    class FakeResponse:
        status_code = 200
        text = "<html><body><p>" + ("Scraped job text. " * 40) + "</p></body></html>"

        def raise_for_status(self) -> None:
            return None

    # The board answers, but not about this posting.
    monkeypatch.setattr(
        hydrator,
        "_load_board_descriptions",
        lambda board, company_slug: {"some-other-posting": "x" * 900},
    )
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: FakeResponse())

    result = hydrate_job_page("https://job-boards.greenhouse.io/novabio/jobs/404404")

    assert result.provider == "apply_page"
    assert "Scraped job text." in result.description


def test_hydrate_job_page_reads_each_board_once(monkeypatch) -> None:
    """Postings cluster by employer, so a board is fetched once per run."""
    import src.ingestion.job_page_hydrator as hydrator

    hydrator.reset_board_cache()
    calls: list[tuple[str, str]] = []

    def record(board: str, company_slug: str) -> dict[str, str]:
        calls.append((board, company_slug))
        return {"1": "y" * 900, "2": "z" * 900}

    monkeypatch.setattr(hydrator, "_load_board_descriptions", record)

    for posting_id in ("1", "2", "1"):
        hydrate_job_page(f"https://job-boards.greenhouse.io/acme/jobs/{posting_id}")

    assert calls == [("greenhouse", "acme")]


def _page_with_postings(*descriptions: str, body: str) -> str:
    """A page carrying one JobPosting block per description, plus visible text."""
    scripts = "".join(
        '<script type="application/ld+json">'
        + json.dumps({"@type": "JobPosting", "description": description})
        + "</script>"
        for description in descriptions
    )

    return f"<html><head>{scripts}</head><body><p>{body}</p></body></html>"


def _serve_page(monkeypatch, html: str) -> None:
    class FakeResponse:
        status_code = 200
        text = html

        def raise_for_status(self) -> None:
            return None

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: FakeResponse())


def test_hydrate_job_page_prefers_structured_data_over_long_page_text(
    monkeypatch,
) -> None:
    """Length does not make scraped text a job description.

    Eightfold pages put their theme settings in the body, which cleared the
    length check and labelled 14 postings with css, html and .net.
    """
    _serve_page(
        monkeypatch,
        _page_with_postings(
            "<p>Build services with Python.</p><ul><li>Run Docker</li></ul>" * 20,
            body='{"themeOptions": {"css": "x"}} ' * 100,
        ),
    )

    result = hydrate_job_page("https://acme.example.com/careers/job/1")

    assert result.provider == "json_ld"
    assert result.status_code == 200
    assert "Build services with Python." in result.description
    assert "- Run Docker" in result.description
    assert "themeOptions" not in result.description
    assert "<p>" not in result.description


def test_hydrate_job_page_scrapes_when_structured_data_is_too_short(
    monkeypatch,
) -> None:
    _serve_page(
        monkeypatch,
        _page_with_postings("See website.", body="Scraped job text. " * 40),
    )

    result = hydrate_job_page("https://acme.example.com/careers/job/1")

    assert result.provider == "apply_page"
    assert "Scraped job text." in result.description


def test_hydrate_job_page_scrapes_when_structured_data_lists_several_jobs(
    monkeypatch,
) -> None:
    """Several postings on one page leave no way to tell which one is meant."""
    _serve_page(
        monkeypatch,
        _page_with_postings(
            "First opening. " * 60,
            "Second opening. " * 60,
            body="Scraped job text. " * 40,
        ),
    )

    result = hydrate_job_page("https://acme.example.com/careers/job/1")

    assert result.provider == "apply_page"
