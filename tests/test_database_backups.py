from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
BACKUP_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "backup_database.sh"
UPLOAD_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "upload_database_backup.sh"
VERIFY_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "verify_database_backup.sh"
RESTORE_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "restore_database.sh"
STATUS_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "check_database_backup_status.sh"
OFFSITE_STATUS_SCRIPT = ROOT_DIR / "deploy" / "scripts" / "check_offsite_backup_status.sh"


def read_file(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_database_backup_scripts_are_executable_and_valid_bash() -> None:
    for script_path in [
        BACKUP_SCRIPT,
        UPLOAD_SCRIPT,
        VERIFY_SCRIPT,
        RESTORE_SCRIPT,
        STATUS_SCRIPT,
        OFFSITE_STATUS_SCRIPT,
    ]:
        assert script_path.stat().st_mode & stat.S_IXUSR
        subprocess.run(["bash", "-n", str(script_path)], check=True)


def test_offsite_backup_upload_dry_run_writes_status_without_network(
    tmp_path: Path,
) -> None:
    backup_file = tmp_path / "joblens_20260807T010000Z.dump"
    backup_file.write_text("backup", encoding="utf-8")
    manifest_file = tmp_path / "joblens_20260807T010000Z.dump.json"
    manifest_file.write_text('{"status": "succeeded"}\n', encoding="utf-8")
    status_file = tmp_path / "latest_backup.json"
    status_file.write_text(
        f'{{"status": "succeeded", "backup_file": "{backup_file}"}}\n',
        encoding="utf-8",
    )
    offsite_status_file = tmp_path / "latest_offsite_backup.json"

    result = subprocess.run(
        [str(UPLOAD_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "BACKUP_STATUS_FILE": str(status_file),
            "OFFSITE_BACKUP_STATUS_FILE": str(offsite_status_file),
            "OFFSITE_BACKUP_URI": "s3://existing-bucket/joblens/backups",
            "OFFSITE_BACKUP_DRY_RUN": "true",
        },
        text=True,
    )

    offsite_payload = offsite_status_file.read_text(encoding="utf-8")

    assert "dry run: aws s3 cp" in result.stdout
    assert '"status": "dry_run"' in offsite_payload
    assert '"dry_run": true' in offsite_payload
    assert (
        "s3://existing-bucket/joblens/backups/joblens_20260807T010000Z.dump"
        in offsite_payload
    )


def test_offsite_backup_status_requires_successful_fresh_s3_copy(tmp_path: Path) -> None:
    offsite_status_file = tmp_path / "latest_offsite_backup.json"
    offsite_status_file.write_text(
        (
            '{"status": "succeeded", '
            '"backup_uri": "s3://existing-bucket/joblens/backups/joblens.dump"}\n'
        ),
        encoding="utf-8",
    )

    healthy = subprocess.run(
        [str(OFFSITE_STATUS_SCRIPT)],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "OFFSITE_BACKUP_STATUS_FILE": str(offsite_status_file),
            "OFFSITE_BACKUP_MAX_AGE_HOURS": "30",
        },
        text=True,
    )

    offsite_status_file.write_text(
        (
            '{"status": "dry_run", '
            '"backup_uri": "s3://existing-bucket/joblens/backups/joblens.dump"}\n'
        ),
        encoding="utf-8",
    )
    dry_run = subprocess.run(
        [str(OFFSITE_STATUS_SCRIPT)],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "OFFSITE_BACKUP_STATUS_FILE": str(offsite_status_file),
            "OFFSITE_BACKUP_MAX_AGE_HOURS": "30",
        },
        text=True,
    )

    assert "Latest off-server backup is healthy" in healthy.stdout
    assert dry_run.returncode == 1
    assert "Latest off-server backup did not succeed" in dry_run.stderr


def test_backup_status_rejects_missing_failed_and_old_backups(tmp_path: Path) -> None:
    status_file = tmp_path / "latest_backup.json"

    def check_status() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(STATUS_SCRIPT)],
            check=False,
            capture_output=True,
            env={
                **os.environ,
                "BACKUP_STATUS_FILE": str(status_file),
                "BACKUP_MAX_AGE_HOURS": "30",
            },
            text=True,
        )

    missing = check_status()
    status_file.write_text('{"status": "failed"}\n', encoding="utf-8")
    failed = check_status()
    status_file.write_text('{"status": "succeeded"}\n', encoding="utf-8")
    recent = check_status()
    two_days_ago = time.time() - 48 * 3600
    os.utime(status_file, (two_days_ago, two_days_ago))
    old = check_status()

    assert recent.returncode == 0, recent.stderr
    assert [missing.returncode, failed.returncode, old.returncode] == [1, 1, 1]
    assert "missing" in missing.stderr
    assert "did not succeed" in failed.stderr
    assert "stale: 48h old" in old.stderr


def test_restore_script_is_dry_run_gated_and_verifies_before_overwrite() -> None:
    script = read_file(RESTORE_SCRIPT)

    assert "DRY_RUN" in script
    assert "Dry run only" in script
    assert "CONFIRM_RESTORE=yes" in script
    assert "Refusing to restore without CONFIRM_RESTORE=yes" in script
    assert "verify_database_backup.sh" in script
    assert "SKIP_RESTORE_VERIFY" in script
    assert "compose stop frontend api django-ops" in script
    assert "pg_restore -U" in script
    assert "--clean --if-exists" in script
    assert "--exit-on-error" in script
    assert "compose up -d" in script
    assert "check_production_health.sh" in script
