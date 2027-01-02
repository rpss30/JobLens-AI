from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
UPTIME_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "check_external_uptime.sh"


def write_fake_curl(path: Path, status_code: str) -> None:
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env bash",
                f"printf '{status_code}'",
                "exit 0",
            ],
        )
        + "\n",
        encoding="utf-8",
    )
    path.chmod(0o700)


def test_external_uptime_script_is_executable_and_valid_bash() -> None:
    assert UPTIME_SCRIPT.stat().st_mode & stat.S_IXUSR
    subprocess.run(["bash", "-n", str(UPTIME_SCRIPT)], check=True)


def test_external_uptime_script_skips_when_unconfigured(tmp_path: Path) -> None:
    status_file = tmp_path / "latest_uptime_check.json"

    result = subprocess.run(
        [str(UPTIME_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "JOBLENS_UPTIME_BASE_URL": "",
            "JOBLENS_DOMAIN": "",
            "UPTIME_STATUS_FILE": str(status_file),
            "SKIP_UPTIME_CHECK_IF_UNCONFIGURED": "true",
        },
        text=True,
    )

    payload = json.loads(status_file.read_text(encoding="utf-8"))

    assert "Skipping external uptime check" in result.stdout
    assert payload["status"] == "skipped"
    assert payload["endpoints"] == []


def test_external_uptime_script_records_successful_endpoint_checks(
    tmp_path: Path,
) -> None:
    status_file = tmp_path / "latest_uptime_check.json"
    fake_curl = tmp_path / "curl"
    write_fake_curl(fake_curl, "200")

    result = subprocess.run(
        [str(UPTIME_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "CURL_BIN": str(fake_curl),
            "JOBLENS_UPTIME_BASE_URL": "https://jobs.test.invalid",
            "UPTIME_PATHS": "/healthz /api/health /ops/login/",
            "UPTIME_STATUS_FILE": str(status_file),
            "UPTIME_DELAY_SECONDS": "1",
        },
        text=True,
    )

    payload = json.loads(status_file.read_text(encoding="utf-8"))

    assert "External uptime check ok" in result.stdout
    assert payload["status"] == "ok"
    assert [endpoint["path"] for endpoint in payload["endpoints"]] == [
        "/healthz",
        "/api/health",
        "/ops/login/",
    ]
    assert {endpoint["status"] for endpoint in payload["endpoints"]} == {"ok"}
    assert {endpoint["status_code"] for endpoint in payload["endpoints"]} == {"200"}


def test_external_uptime_script_records_failure_and_dry_run_alert(
    tmp_path: Path,
) -> None:
    status_file = tmp_path / "latest_uptime_check.json"
    fake_curl = tmp_path / "curl"
    write_fake_curl(fake_curl, "503")

    result = subprocess.run(
        [str(UPTIME_SCRIPT)],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "CURL_BIN": str(fake_curl),
            "JOBLENS_UPTIME_BASE_URL": "https://jobs.test.invalid",
            "UPTIME_PATHS": "/healthz",
            "UPTIME_STATUS_FILE": str(status_file),
            "UPTIME_RETRIES": "1",
            "ALERT_ON_FAILURE": "true",
            "ALERT_DRY_RUN": "true",
        },
        text=True,
    )

    payload = json.loads(status_file.read_text(encoding="utf-8"))

    assert result.returncode == 1
    assert "dry run: would send external_uptime_failed alert" in result.stdout
    assert payload["status"] == "failed"
    assert payload["endpoints"][0]["status"] == "failed"
    assert payload["endpoints"][0]["status_code"] == "503"
