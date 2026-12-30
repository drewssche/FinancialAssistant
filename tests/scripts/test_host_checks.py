import asyncio
from pathlib import Path
import tempfile

import pytest

from app.services import host_checks
from scripts import host_timer, run_financial_reports


def test_host_timer_socket(monkeypatch):
    calls = []
    monkeypatch.setattr(
        host_checks, "observe", lambda alerts, sample: calls.append(sample)
    )

    def check(settings, *, check_only):
        assert check_only
        return {"status": "due"}

    monkeypatch.setattr(run_financial_reports, "run", check)

    async def verify():
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            path = Path(tmp) / "ops.sock"
            monkeypatch.setenv("FINASSIST_OPS_SOCKET", str(path))
            assert host_timer.request({}) is None
            async with host_checks.host_checks(None, object()):
                assert path.stat().st_mode & 0o777 == 0o600
                assert (
                    await asyncio.to_thread(host_timer.request, {"check": "reports"})
                    == "due"
                )
                assert (
                    await asyncio.to_thread(host_timer.request, {"sample": 42})
                    == "recorded"
                )
                assert await asyncio.to_thread(host_timer.request, {"other": 42}) == ""
                with pytest.raises(RuntimeError):
                    async with host_checks.host_checks(None, object()):
                        pytest.fail("another server replaced a live socket")
                assert (
                    await asyncio.to_thread(host_timer.request, {"check": "reports"})
                    == "due"
                )
            assert not path.exists()
            assert calls == [42]

    asyncio.run(verify())


@pytest.mark.parametrize("reply", ["due", "", "idle", None])
def test_report_fallback(monkeypatch, reply):
    launches = []
    monkeypatch.setattr(host_timer, "request", lambda payload: reply)
    monkeypatch.setattr(
        host_timer.os, "execv", lambda path, args: launches.append(args[-1])
    )
    host_timer.reports()
    assert launches == ([] if reply == "idle" else ["scripts.run_financial_reports"])
