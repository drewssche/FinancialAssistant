from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from time import time
from io import BytesIO
from unittest.mock import Mock

import pytest

from scripts import backup_queue as backup
from scripts.check_backup_health import check_backup_health


@pytest.fixture
def spool(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, 'sleep', lambda seconds: None)
    monkeypatch.setenv("BACKUP_REMOTE_DIR", "test:backups")
    monkeypatch.setenv("POSTGRES_USER", "test")
    monkeypatch.setenv("POSTGRES_DB", "test")
    monkeypatch.setenv("BACKUP_ENCRYPTION_PASSWORD_FILE", str(tmp_path / "password"))
    monkeypatch.setattr(backup.subprocess, "Popen", lambda *args, **kwargs: Mock(
        stdout=BytesIO(b"PGDMP private content"), returncode=0,
        wait=Mock(return_value=0), poll=Mock(return_value=0),
    ))
    return tmp_path


def commands(*, fail_upload=False, fail_retention=False, fail_dump=False, late_error=False, corrupt=False):
    remote = {}
    def run(args, **kwargs):
        if args[0] == "docker":
            if fail_dump:
                raise subprocess.CalledProcessError(1, "docker")
            kwargs["stdout"].write(b"PGDMP private content")
        elif args[0] == "openssl":
            Path(args[args.index("-out") + 1]).write_bytes(b"encrypted" * 8)
        elif args[:2] == ["rclone", "copyto"]:
            if fail_upload:
                raise subprocess.CalledProcessError(1, "rclone")
            remote[args[3]] = Path(args[2]).read_bytes()
            if late_error:
                raise subprocess.CalledProcessError(1, "rclone", stderr=b'500 Server Error')
        elif args[:2] == ['rclone', 'cat']:
            if args[2] not in remote:
                raise subprocess.CalledProcessError(1, 'rclone', stderr=b'404')
            kwargs['stdout'].write(b'corrupt' if corrupt else remote[args[2]])
        elif args[:2] == ["rclone", "lsjson"]:
            if fail_retention:
                raise subprocess.CalledProcessError(1, "rclone")
            rows = [{"Name": Path(k).name, "Path": Path(k).name, "Size": len(data)} for k, data in remote.items()]
            return Mock(stdout=json.dumps(rows))
        elif args[:2] == ["rclone", "delete"]:
            for name in kwargs['input'].decode().splitlines():
                del remote[args[2]+'/'+name]
    return run


def test_failed_upload_retains_encrypted_copy_then_retries(spool, monkeypatch):
    monkeypatch.setattr(backup, "run_command", commands(fail_upload=True))
    assert backup.backup(spool) == 1
    pending = backup.archives(spool)
    assert len(pending) == 1
    assert pending[0].read_bytes() == b"encrypted" * 8
    assert not list(spool.glob(".creating-*"))
    assert not (spool / "last-upload.json").exists()
    monkeypatch.setattr(backup, "run_command", commands())
    assert backup.backup(spool) == 0
    assert backup.archives(spool) == []
    status = json.loads((spool / "last-run.json").read_text())
    assert status["uploaded_count"] == 2
    assert check_backup_health(spool)[0]


def test_retention_failure_does_not_hide_uploaded_backup(spool, monkeypatch):
    monkeypatch.setattr(backup, "run_command", commands(fail_retention=True))
    assert backup.backup(spool) == 1
    status = json.loads((spool / "last-run.json").read_text())
    assert status["upload"] == "ok"
    assert status["retention"] == "failed"
    assert (spool / "last-upload.json").exists()
    assert check_backup_health(spool) == (False, "external_backup=recent retention=failed")


def test_retry_preserves_status_when_queue_empty_and_never_creates_new_dump(spool, monkeypatch):
    failed = commands(fail_upload=True)
    monkeypatch.setattr(backup, 'run_command', failed)
    assert backup.backup(spool) == 1
    queued, = backup.archives(spool)
    monkeypatch.setattr(backup, 'create_archive', lambda *a, **kw: pytest.fail('unexpected dump'))
    monkeypatch.setattr(backup, 'run_command', commands())
    assert backup.backup(spool, retry=True) == 0
    status = (spool / 'last-run.json').read_bytes()
    assert json.loads(status)['verified_latest'] == queued.name
    assert not queued.exists()
    assert backup.backup(spool, retry=True) == 0
    assert (spool / 'last-run.json').read_bytes() == status


def test_cloud_retention_is_bounded_by_day_and_decimal_size():
    names = [f"financialassistant-202612{day}T011500000001Z.dump.enc" for day in range(24, 31)]
    files = dict.fromkeys(names, 25_000_000)
    assert backup.remote_expired(files, names[-1], days=3, limit=100_000_000) == names[:-3]
    files[names[-1]] = 50_000_001
    assert backup.remote_expired(files, names[-1], days=3, limit=100_000_000) == names[:-2]
    for latest in (names[-2], 'missing'):
        with pytest.raises(ValueError):
            backup.remote_expired(files, latest, days=3, limit=100_000_000)
    with pytest.raises(ValueError):
        backup.remote_expired(files, names[-1], days=3, limit=50_000_000)


def test_cloud_delete_is_exact_and_guarded_by_verified_source(monkeypatch):
    old = 'financialassistant-20261225T011500Z.dump.enc'
    recent = 'financialassistant-20261230T011500Z.dump.enc'
    names = [old, recent, 'subfolder/'+old, 'holiday.dump.enc', 'financialassistant-unknown.dump.enc']
    deleted = []

    def run(args, **kwargs):
        if args[1] == 'lsjson':
            return Mock(stdout=json.dumps([dict(Name=Path(n).name, Path=n, Size=44) for n in names if n not in deleted]))
        assert args[1] == 'delete' and '--files-from-raw' in args and '--include' not in args
        deleted.extend(kwargs['input'].decode().splitlines())

    monkeypatch.setattr(backup, "run_command", run)
    with pytest.raises(ValueError):
        backup.prune_remote('test:backups', recent, 99, days=3, limit=100)
    assert not deleted
    assert backup.prune_remote('test:backups', recent, 44, days=3, limit=100) == 1
    assert deleted == [old]


def test_failed_old_retry_still_prunes_after_verified_new_copy(spool, monkeypatch):
    old = spool / ('financialassistant-' + datetime.now(timezone.utc).strftime('%Y%m%dT000000Z') + '.dump.enc')
    old.write_bytes(b'old')
    run = commands()

    def commands_with_old_error(args, **kwargs):
        if args[0] == 'rclone' and any(value.endswith(old.name) for value in args):
            raise subprocess.CalledProcessError(1, 'rclone')
        return run(args, **kwargs)

    monkeypatch.setattr(backup, 'run_command', commands_with_old_error)
    assert backup.backup(spool) == 1
    result = json.loads((spool/'last-run.json').read_text())
    assert result['retention'] == 'ok' and result['upload'] == 'failed'
    assert old.exists()


def test_failed_dump_keeps_existing_queue_and_removes_plaintext(spool, monkeypatch):
    old = spool / "financialassistant-20261010T040000Z.dump.enc"
    old.write_bytes(b"previous encrypted")
    monkeypatch.setattr(backup, "run_command", commands(fail_dump=True))
    monkeypatch.setattr(backup.subprocess, "Popen", lambda *args, **kwargs: Mock(
        stdout=BytesIO(b"partial dump"), returncode=1,
        wait=Mock(return_value=1), poll=Mock(return_value=1),
    ))
    assert backup.backup(spool) == 1
    assert old.read_bytes() == b"previous encrypted"
    assert not list(spool.glob(".creating-*"))


def test_queue_limits_remove_oldest_and_preserve_newest(spool):
    for index in range(3):
        (spool / f"financialassistant-2026101{index}T040000Z.dump.enc").write_bytes(b"0123456789")
    assert backup.trim_queue(spool, max_bytes=20, max_age_days=7) == 1
    files = backup.archives(spool)
    os.utime(files[0], (time() - 8 * 86400, time() - 8 * 86400))
    assert backup.trim_queue(spool, max_bytes=20, max_age_days=7) == 1
    assert backup.archives(spool)[0].name.endswith("12T040000Z.dump.enc")


def test_fresh_upload_of_old_snapshot_is_still_stale(spool):
    backup.atomic_json(spool / "last-upload.json", {"object": "financialassistant-20261010T040000Z.dump.enc", "uploaded_at": time()})
    healthy, message = check_backup_health(spool, now=datetime(2026, 10, 12, tzinfo=timezone.utc))
    assert not healthy
    assert "stale" in message


def test_remote_failure_reason_does_not_expose_stderr():
    error = subprocess.CalledProcessError(1, "rclone", stderr=b"private remote: 410 Gone token=secret")
    assert backup.failure_reason(error) == "http_410"


def test_late_provider_error_requires_matching_download(spool, monkeypatch):
    monkeypatch.setattr(backup, 'run_command', commands(late_error=True))
    assert backup.backup(spool) == 0
    assert not backup.archives(spool)
    status = json.loads((spool / 'last-run.json').read_text())
    assert status['verified_after_upload_error'] == 1
    evidence = json.loads((spool / 'last-upload.json').read_text())
    assert evidence['verification'] == 'sha256_readback'


def test_successful_upload_with_corrupt_readback_keeps_source(spool, monkeypatch):
    monkeypatch.setattr(backup, 'run_command', commands(corrupt=True))
    assert backup.backup(spool) == 1
    assert len(backup.archives(spool)) == 1
    assert not (spool / 'last-upload.json').exists()
    assert not list(spool.glob('.verifying-*'))


def test_newest_snapshot_is_sent_first_and_stays_latest_evidence(spool, monkeypatch):
    older = spool / 'financialassistant-20261022T010000Z.dump.enc'
    newer = spool / 'financialassistant-20261023T010000Z.dump.enc'
    older.write_bytes(b'old')
    newer.write_bytes(b'new')
    sent = []
    run = commands()
    def observe(args, **kwargs):
        if args[:2] == ['rclone', 'copyto']:
            sent.append(Path(args[2]).name)
        run(args, **kwargs)
    monkeypatch.setattr(backup, 'run_command', observe)
    assert backup.upload_queue(spool, 'test:backups', {'uploaded_count': 0})
    assert sent == [newer.name, older.name]
    assert json.loads((spool / 'last-upload.json').read_text())['object'] == newer.name
