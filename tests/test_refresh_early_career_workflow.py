from pathlib import Path


WORKFLOW_PATH = Path(".github/workflows/refresh-early-career-jobs.yml")
CANADA_WORKFLOW_PATH = Path(".github/workflows/refresh-canada-jobs.yml")


def test_early_career_refresh_runs_on_its_own_day() -> None:
    """
    Both refreshes draw on the same Groq allowance of 200,000 tokens a day,
    and one full re-label of either is most of it. Sharing a day would mean
    whichever ran second finished on the dictionary.
    """
    workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")
    canada_text = CANADA_WORKFLOW_PATH.read_text(encoding="utf-8")

    def weekday(text: str) -> str:
        line = next(line for line in text.splitlines() if "cron:" in line)
        return line.split()[-1].rstrip('"')

    assert weekday(workflow_text) != weekday(canada_text)


def test_early_career_refresh_merges_only_after_the_suite_passes() -> None:
    workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")

    tests_index = workflow_text.index("- name: Run test suite")
    merge_index = workflow_text.index("gh pr merge")

    assert tests_index < merge_index
    assert "--squash --delete-branch" in workflow_text

    # A merge made with GITHUB_TOKEN raises no push event, so the deploy has
    # to be asked for explicitly or the refreshed dataset never ships.
    assert "actions: write" in workflow_text
    assert merge_index < workflow_text.index("gh workflow run deploy-production.yml")


def test_early_career_refresh_retries_the_deploy_dispatch() -> None:
    """The dataset is already merged by then, so a lost dispatch strands it."""
    workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")

    deploy_block = workflow_text[workflow_text.index("- name: Deploy the refreshed dataset"):]

    assert "for attempt in 1 2 3" in deploy_block
    assert "merged" in deploy_block


def test_early_career_refresh_commits_both_the_index_and_the_dataset() -> None:
    """
    The built dataset is derived from the raw index, so committing one
    without the other leaves a build nobody can reproduce from the repository.
    """
    workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")

    commit_block = workflow_text[
        workflow_text.index("- name: Create refresh branch and commit") :
        workflow_text.index("- name: Build pull request summary")
    ]

    assert "data/processed/early_career_global_jobs.csv" in commit_block
    assert "data/raw/simplify_new_grad_jobs.csv" in commit_block
