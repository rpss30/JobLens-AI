"""Best-effort text extraction for public job application pages."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser

import requests


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (compatible; JobLensBot/1.0; +https://joblens.local)"
)
DEFAULT_MIN_TEXT_CHARS = 500
DEFAULT_MAX_TEXT_CHARS = 12_000

# Boards that publish their postings through an API, so the description can be
# read directly instead of scraped out of a rendered page. Every other host
# still goes through the HTML path below.
ATS_URL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "greenhouse",
        re.compile(
            r"(?:job-boards|boards)\.greenhouse\.io/([^/?#]+)/jobs/([^/?#]+)",
            re.IGNORECASE,
        ),
    ),
    ("lever", re.compile(r"jobs\.lever\.co/([^/?#]+)/([^/?#]+)", re.IGNORECASE)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)/([^/?#]+)", re.IGNORECASE)),
)

_BLOCK_TAGS = {
    "article",
    "br",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "p",
    "section",
    "tr",
}
_SKIP_TAGS = {
    "footer",
    "form",
    "head",
    "header",
    "iframe",
    "nav",
    "noscript",
    "script",
    "style",
    "svg",
}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_WHITESPACE_PATTERN = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES_PATTERN = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class JobPageHydrationResult:
    description: str
    provider: str
    status_code: int | None = None
    error: str = ""


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_body = False
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        tag_name = tag.lower()

        if tag_name == "body":
            self._in_body = True

        if not self._in_body:
            return

        if self._skip_depth:
            if tag_name not in _VOID_TAGS:
                self._skip_depth += 1
            return

        if tag_name in _SKIP_TAGS:
            self._skip_depth = 1
            return

        if tag_name in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_startendtag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag_name = tag.lower()

        if self._skip_depth:
            self._skip_depth -= 1
            return

        if self._in_body and tag_name in _BLOCK_TAGS:
            self._parts.append("\n")

        if tag_name == "body":
            self._in_body = False

    def handle_data(self, data: str) -> None:
        if self._in_body and not self._skip_depth:
            self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts)


def extract_visible_job_text(
    html: str,
    *,
    max_chars: int = DEFAULT_MAX_TEXT_CHARS,
) -> str:
    """Extract readable body text from a generic application page."""
    parser = _VisibleTextParser()
    parser.feed(html)
    text = unescape(parser.text()).replace("\xa0", " ")
    lines: list[str] = []

    for raw_line in text.splitlines():
        line = _WHITESPACE_PATTERN.sub(" ", raw_line).strip()

        if not line or _is_boilerplate_line(line):
            continue

        lines.append(line)

    cleaned_text = _BLANK_LINES_PATTERN.sub("\n\n", "\n".join(lines)).strip()
    return cleaned_text[:max_chars].strip()


def identify_ats_posting(url: str) -> tuple[str, str, str] | None:
    """Return (board, company slug, posting id) when a URL names a known board."""
    cleaned_url = str(url or "")

    for board, pattern in ATS_URL_PATTERNS:
        match = pattern.search(cleaned_url)

        if match:
            return board, match.group(1), match.group(2)

    return None


def _load_board_descriptions(board: str, company_slug: str) -> dict[str, str]:
    """Return every posting description on one board, keyed by posting id.

    A whole board is read at once and held for the run because a batch of
    postings is mostly a handful of employers: fetching per posting would
    repeat the same request for every opening a company has listed.
    """
    # Imported here so the HTML path, which is all most hosts can offer, does
    # not drag three API clients in with it.
    from src.ingestion.ashby_client import fetch_ashby_postings, normalize_ashby_posting
    from src.ingestion.greenhouse_client import (
        fetch_greenhouse_jobs,
        normalize_greenhouse_job,
    )
    from src.ingestion.lever_client import fetch_lever_postings, normalize_lever_posting

    if board == "greenhouse":
        postings = fetch_greenhouse_jobs(company_slug)
        normalize = lambda posting: normalize_greenhouse_job(posting, company_slug)
    elif board == "lever":
        postings = fetch_lever_postings(company_slug)
        normalize = lambda posting: normalize_lever_posting(posting, company_slug)
    else:
        postings = fetch_ashby_postings(company_slug)
        normalize = lambda posting: normalize_ashby_posting(
            posting,
            company_name=company_slug,
            job_board_name=company_slug,
        )

    descriptions: dict[str, str] = {}

    for posting in postings:
        posting_id = str(posting.get("id") or "").strip()

        if not posting_id:
            continue

        descriptions[posting_id] = str(normalize(posting).get("description") or "")

    return descriptions


_BOARD_CACHE: dict[tuple[str, str], dict[str, str] | None] = {}


def hydrate_from_ats_board(
    url: str,
    *,
    min_text_chars: int = DEFAULT_MIN_TEXT_CHARS,
    max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
) -> JobPageHydrationResult | None:
    """Read a posting from its board's API, or None when the URL is not one.

    Returning None rather than a failure keeps the decision in one place: the
    caller falls through to the HTML path, which is all an application page
    rendered in the browser can offer.

    The boards are read through the same clients the ingestion already uses,
    so the description arrives already cleaned. That matters: Lever sends a
    section body as one HTML string, and the client knows not to walk it a
    character at a time.
    """
    identified = identify_ats_posting(url)

    if identified is None:
        return None

    board, company_slug, posting_id = identified
    cache_key = (board, company_slug)

    if cache_key not in _BOARD_CACHE:
        try:
            _BOARD_CACHE[cache_key] = _load_board_descriptions(board, company_slug)
        except Exception as error:  # noqa: BLE001 - any board failure is the same here
            _BOARD_CACHE[cache_key] = None
            return JobPageHydrationResult(
                description="",
                provider="source_index_fallback",
                error=f"{board} board unavailable: {type(error).__name__}: {error}",
            )

    descriptions = _BOARD_CACHE[cache_key]

    if descriptions is None:
        return JobPageHydrationResult(
            description="",
            provider="source_index_fallback",
            error=f"{board} board unavailable",
        )

    description = descriptions.get(posting_id, "").strip()

    if len(description) < min_text_chars:
        return JobPageHydrationResult(
            description="",
            provider="source_index_fallback",
            error=(
                f"{board} board carried no usable description for this posting "
                f"({len(description)} chars)"
            ),
        )

    return JobPageHydrationResult(
        description=description[:max_text_chars],
        provider=f"{board}_api",
    )


def reset_board_cache() -> None:
    """Forget every board read so far. Used by tests."""
    _BOARD_CACHE.clear()


def read_structured_description(html: str) -> str:
    """Return the description a page publishes as schema.org JobPosting data.

    Sites embed this so search engines can index the posting, so it holds the
    job and none of the page around it. A page listing several postings gives
    no way to tell which one the URL meant, so it is left to the scraper.
    """
    # Imported here for the same reason as the board clients above.
    from src.ingestion.ats_normalizers import clean_html_document
    from src.ingestion.career_page_client import extract_job_postings_from_html

    postings = extract_job_postings_from_html(html)

    if len(postings) != 1:
        return ""

    return clean_html_document(postings[0].get("description"))


def hydrate_job_page(
    url: str,
    *,
    timeout_seconds: int = 15,
    min_text_chars: int = DEFAULT_MIN_TEXT_CHARS,
    max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
) -> JobPageHydrationResult:
    """Return the job text behind a URL: board API, then JSON-LD, then scraping.

    Scraping is the fallback, not the first choice. Workday, Oracle and iCIMS
    render their postings in the browser, so a fetch of those returns the page
    shell: that is what left 179 of 298 postings holding a placeholder instead
    of a description.
    """
    cleaned_url = str(url or "").strip()

    if not cleaned_url:
        return JobPageHydrationResult(
            description="",
            provider="source_index_fallback",
            error="missing source URL",
        )

    from_board = hydrate_from_ats_board(
        cleaned_url,
        min_text_chars=min_text_chars,
        max_text_chars=max_text_chars,
    )

    if from_board is not None and from_board.description:
        return from_board

    try:
        response = requests.get(
            cleaned_url,
            timeout=timeout_seconds,
            headers={"User-Agent": DEFAULT_USER_AGENT},
        )
        response.raise_for_status()
    except requests.RequestException as error:
        status_code = getattr(getattr(error, "response", None), "status_code", None)
        return JobPageHydrationResult(
            description="",
            provider="source_index_fallback",
            status_code=status_code,
            error=f"{type(error).__name__}: {error}",
        )

    # Tried before scraping rather than after it fails, because scraped text
    # can be long enough to pass and still not be the job: some pages carry
    # thousands of characters of theme settings in the body.
    structured_description = read_structured_description(response.text)

    if len(structured_description) >= min_text_chars:
        return JobPageHydrationResult(
            description=structured_description[:max_text_chars],
            provider="json_ld",
            status_code=response.status_code,
        )

    description = extract_visible_job_text(
        response.text,
        max_chars=max_text_chars,
    )

    if len(description) < min_text_chars:
        return JobPageHydrationResult(
            description="",
            provider="source_index_fallback",
            status_code=response.status_code,
            error=(
                "application page did not expose enough static job text "
                f"({len(description)} chars)"
            ),
        )

    return JobPageHydrationResult(
        description=description,
        provider="apply_page",
        status_code=response.status_code,
    )


def _is_boilerplate_line(line: str) -> bool:
    lowered = line.casefold()
    boilerplate = {
        "apply",
        "back to jobs",
        "job application",
        "search again",
        "skip to main content",
    }

    if lowered in boilerplate:
        return True

    if lowered.startswith("please enable cookies") and len(line) < 90:
        return True

    if lowered.startswith("enable javascript") and len(line) < 90:
        return True

    return False
