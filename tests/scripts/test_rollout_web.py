import pytest

from scripts import rollout_web as web


@pytest.mark.parametrize("scenario", ["ok", "rollback", "warm_failure", "schema"])
def test_rolling_release_only_switches_to_ready_candidate(
    monkeypatch, tmp_path, scenario
):
    site, snippet = tmp_path / "site", tmp_path / "snippet"
    for p in [site, snippet]:
        p.write_bytes(b"header\n" + web.LIVE + b"\n")
    monkeypatch.setattr(web, "NGINX", (site, snippet))
    events = []
    active = "old"

    def mock_run(*args):
        nonlocal active
        if args[:2] == ("git", "rev-parse"):
            return "new"
        if args[:2] == ("git", "diff") and scenario == "schema":
            return "alembic/versions/change.py"
        if args[:3] == ("docker", "image", "inspect"):
            if "Labels" in args[4]:
                return "new"
            return "old" if "rollback-old" in args[-1] else "new"
        if args[:3] == ("docker", "compose", "ps"):
            return "app"
        if args[:2] == ("docker", "inspect"):
            return active if args[-1] == "app" else "new"
        if args[:3] == ("docker", "compose", "up"):
            assert web.WARM in site.read_bytes() and web.WARM in snippet.read_bytes()
            assert args[-1] == "app" and "--no-deps" in args
            events.append("update")
            if scenario == "rollback" and events.count("update") == 1:
                raise RuntimeError("failed")
            active = "old" if scenario == "rollback" else "new"
        if args[:2] == ("docker", "rm"):
            events.append("removed")
        return ""

    def ready(port, *args):
        events.append(port)
        if scenario == "warm_failure" and port == 18001:
            raise RuntimeError("failed")

    def reload_proxy():
        if web.WARM in site.read_bytes():
            assert 18001 in events and web.WARM in snippet.read_bytes()
        else:
            assert events[-1] == 8001 and web.LIVE in snippet.read_bytes()

    monkeypatch.setattr(web, "run", mock_run)
    monkeypatch.setattr(web, "wait_ready", ready)
    monkeypatch.setattr(web, "reload_proxy", reload_proxy)
    if scenario == "ok":
        web.rollout("old")
        assert events.count("update") == 1 and active == "new"
    else:
        with pytest.raises(RuntimeError, match="failed|schema"):
            web.rollout("old")
        assert active == "old"
        assert events.count("update") == (2 if scenario == "rollback" else 0)
    for p in [site, snippet]:
        assert p.read_bytes() == b"header\n" + web.LIVE + b"\n"
    assert not events if scenario == "schema" else events[-1] == "removed"
