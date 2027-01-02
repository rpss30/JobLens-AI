from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
DISK_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "check_disk_usage.sh"
STATUS_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "check_operations_status.sh"
LOG_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "collect_operations_logs.sh"
LOG_AGGREGATION_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "aggregate_operations_logs.sh"
LOG_AGGREGATION_STATUS_SCRIPT = (
    ROOT_DIR / "deploy" / "scripts" / "check_log_aggregation_status.sh"
)
INGESTION_STATUS_SCRIPT = (
    ROOT_DIR / "deploy" / "scripts" / "check_ingestion_refresh_status.sh"
)
OFFSITE_STATUS_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "check_offsite_backup_status.sh"
ALERT_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "send_operations_alert.sh"


def test_operations_monitoring_scripts_are_executable_and_valid_bash() -> None:
    for script_path in [
        DISK_SCRIPT,
        STATUS_SCRIPT,
        LOG_SCRIPT,
        LOG_AGGREGATION_SCRIPT,
        LOG_AGGREGATION_STATUS_SCRIPT,
        INGESTION_STATUS_SCRIPT,
        OFFSITE_STATUS_SCRIPT,
        ALERT_SCRIPT,
    ]:
        assert script_path.stat().st_mode & stat.S_IXUSR
        subprocess.run(["bash", "-n", str(script_path)], check=True)


def test_disk_check_passes_for_root_path_with_high_thresholds() -> None:
    result = subprocess.run(
        [str(DISK_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "DISK_PATHS": "/",
            "DISK_WARN_PERCENT": "95",
            "DISK_CRITICAL_PERCENT": "99",
        },
        text=True,
    )

    assert "ok disk usage: /" in result.stdout


def test_operations_status_writes_json_when_checks_are_skipped(tmp_path: Path) -> None:
    status_file = tmp_path / "latest_status.json"

    result = subprocess.run(
        [str(STATUS_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "MONITOR_STATUS_FILE": str(status_file),
            "SKIP_COMPOSE_CHECK": "true",
            "SKIP_PUBLIC_HEALTH_CHECK": "true",
            "SKIP_BACKUP_STATUS_CHECK": "true",
            "SKIP_OFFSITE_BACKUP_CHECK": "true",
            "SKIP_INGESTION_REFRESH_CHECK": "true",
            "SKIP_LOG_AGGREGATION_CHECK": "true",
            "SKIP_DISK_CHECK": "true",
        },
        text=True,
    )

    payload = json.loads(status_file.read_text(encoding="utf-8"))

    assert "Operations status ok" in result.stdout
    assert payload["status"] == "ok"
    assert [check["name"] for check in payload["checks"]] == [
        "compose_services",
        "public_health",
        "database_backup",
        "offsite_backup",
        "ingestion_refresh",
        "log_aggregation",
        "disk_usage",
    ]
    assert {check["status"] for check in payload["checks"]} == {"skipped"}


def test_operations_status_records_alert_delivery_after_failed_check(
    tmp_path: Path,
) -> None:
    status_file = tmp_path / "latest_status.json"

    result = subprocess.run(
        [str(STATUS_SCRIPT)],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "MONITOR_STATUS_FILE": str(status_file),
            "SKIP_COMPOSE_CHECK": "true",
            "SKIP_PUBLIC_HEALTH_CHECK": "true",
            "SKIP_BACKUP_STATUS_CHECK": "true",
            "SKIP_OFFSITE_BACKUP_CHECK": "false",
            "OFFSITE_BACKUP_STATUS_FILE": str(tmp_path / "missing_offsite.json"),
            "SKIP_INGESTION_REFRESH_CHECK": "true",
            "SKIP_LOG_AGGREGATION_CHECK": "true",
            "SKIP_DISK_CHECK": "true",
            "ALERT_ON_FAILURE": "true",
            "ALERT_DRY_RUN": "true",
        },
        text=True,
    )

    payload = json.loads(status_file.read_text(encoding="utf-8"))
    checks_by_name = {check["name"]: check for check in payload["checks"]}

    assert result.returncode == 1
    assert "dry run: would send operations_status_failed alert" in result.stdout
    assert checks_by_name["offsite_backup"]["status"] == "failed"
    assert checks_by_name["alert_delivery"]["status"] == "ok"


def test_alert_script_dry_run_uses_status_file_without_network(tmp_path: Path) -> None:
    status_file = tmp_path / "latest_status.json"
    status_file.write_text('{"status": "failed"}\n', encoding="utf-8")

    result = subprocess.run(
        [str(ALERT_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "ALERT_STATUS_FILE": str(status_file),
            "ALERT_DRY_RUN": "true",
        },
        text=True,
    )

    assert "dry run: would send operations_status_failed alert" in result.stdout


def test_log_aggregation_writes_normalized_jsonl_without_real_services(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker_bin = bin_dir / "docker"
    journalctl_bin = bin_dir / "journalctl"
    log_dir = tmp_path / "aggregated"

    docker_bin.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == "compose" && "$*" == *" logs "* ]]; then
  service="${@: -1}"
  printf '2026-08-07T12:00:00Z %s ready\\n' "$service"
  exit 0
fi
echo "unexpected docker command: $*" >&2
exit 1
""",
        encoding="utf-8",
    )
    journalctl_bin.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
unit="unknown"
while [[ $# -gt 0 ]]; do
  if [[ "$1" == "-u" ]]; then
    shift
    unit="$1"
  fi
  shift || true
done
printf '2026-08-07T12:01:00+00:00 host %s ok\\n' "$unit"
""",
        encoding="utf-8",
    )
    docker_bin.chmod(0o755)
    journalctl_bin.chmod(0o755)

    result = subprocess.run(
        [str(LOG_AGGREGATION_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "LOG_AGGREGATION_DIR": str(log_dir),
            "LOG_AGGREGATION_RUN_ID": "20260807T120000Z",
            "LOG_AGGREGATION_LINES": "2",
            "LOG_AGGREGATION_RETENTION_DAYS": "7",
            "PYTHON_BIN": sys.executable,
        },
        text=True,
    )

    status = json.loads((log_dir / "latest_log_aggregation.json").read_text())
    records = [
        json.loads(line)
        for line in (log_dir / "20260807T120000Z.jsonl").read_text().splitlines()
    ]

    assert "Operations log aggregation succeeded" in result.stdout
    assert status["status"] == "succeeded"
    assert status["line_count"] == 8
    assert status["retention_days"] == 7
    assert {record["source"] for record in records} == {"compose", "systemd"}
    assert {"caddy", "frontend", "api", "django-ops", "db"} <= {
        record["name"] for record in records
    }
    assert "joblens-ingestion-refresh.service" in {
        record["name"] for record in records
    }


def test_log_aggregation_status_requires_successful_fresh_run(tmp_path: Path) -> None:
    status_file = tmp_path / "latest_log_aggregation.json"
    status_file.write_text('{"status": "succeeded"}\n', encoding="utf-8")

    healthy = subprocess.run(
        [str(LOG_AGGREGATION_STATUS_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "LOG_AGGREGATION_STATUS_FILE": str(status_file),
            "LOG_AGGREGATION_MAX_AGE_HOURS": "6",
        },
        text=True,
    )

    status_file.write_text('{"status": "failed"}\n', encoding="utf-8")
    failed = subprocess.run(
        [str(LOG_AGGREGATION_STATUS_SCRIPT)],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "LOG_AGGREGATION_STATUS_FILE": str(status_file),
            "LOG_AGGREGATION_MAX_AGE_HOURS": "6",
        },
        text=True,
    )

    assert "Latest log aggregation is healthy" in healthy.stdout
    assert failed.returncode == 1
    assert "Latest log aggregation did not succeed" in failed.stderr
