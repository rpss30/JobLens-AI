from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
REFRESH_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "run_ingestion_refresh.sh"
STATUS_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "check_ingestion_refresh_status.sh"


def test_ingestion_scheduler_scripts_are_executable_and_valid_bash() -> None:
    for script_path in [REFRESH_SCRIPT, STATUS_SCRIPT]:
        assert script_path.stat().st_mode & stat.S_IXUSR
        subprocess.run(["bash", "-n", str(script_path)], check=True)


def test_ingestion_status_script_detects_missing_failed_and_stale_statuses(
    tmp_path: Path,
) -> None:
    missing_status = tmp_path / "missing.json"
    missing = subprocess.run(
        [str(STATUS_SCRIPT)],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "INGESTION_STATUS_FILE": str(missing_status),
            "INGESTION_MAX_AGE_HOURS": "1",
        },
        text=True,
    )

    assert missing.returncode == 1
    assert "Ingestion refresh status file is missing" in missing.stderr

    failed_status = tmp_path / "failed.json"
    failed_status.write_text('{"status": "failed"}\n', encoding="utf-8")
    failed = subprocess.run(
        [str(STATUS_SCRIPT)],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "INGESTION_STATUS_FILE": str(failed_status),
            "INGESTION_MAX_AGE_HOURS": "1",
        },
        text=True,
    )

    assert failed.returncode == 1
    assert "Latest ingestion refresh did not succeed" in failed.stderr

    stale_status = tmp_path / "stale.json"
    stale_status.write_text('{"status": "succeeded"}\n', encoding="utf-8")
    stale_epoch = time.time() - 7200
    os.utime(stale_status, (stale_epoch, stale_epoch))
    stale = subprocess.run(
        [str(STATUS_SCRIPT)],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "INGESTION_STATUS_FILE": str(stale_status),
            "INGESTION_MAX_AGE_HOURS": "1",
        },
        text=True,
    )

    assert stale.returncode == 1
    assert "Latest successful ingestion refresh is stale" in stale.stderr

    healthy_status = tmp_path / "healthy.json"
    healthy_status.write_text('{"status": "succeeded"}\n', encoding="utf-8")
    healthy = subprocess.run(
        [str(STATUS_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "INGESTION_STATUS_FILE": str(healthy_status),
            "INGESTION_MAX_AGE_HOURS": "1",
        },
        text=True,
    )

    assert "Latest ingestion refresh is healthy" in healthy.stdout
