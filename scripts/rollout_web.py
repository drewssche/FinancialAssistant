"""Roll out a previously verified, tagged web image on the project VPS.

For releases without schema changes. Run under systemd-run so SSH loss cannot
interrupt the switchover. Nothing here builds images or updates dependencies.
"""

import fcntl
from http.client import HTTPConnection
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

NGINX = (
    Path("/etc/nginx/sites-available/financeweaselapp"),
    Path("/etc/nginx/snippets/financialassistant-receipt-ocr.conf"),
)
LIVE = b"proxy_pass http://127.0.0.1:8001;"
WARM = b"proxy_pass http://127.0.0.1:18001;"
IMAGE = "financialassistant-app"
COMPOSE = ("docker", "compose")


def run(*cmd):
    return subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, text=True
    ).stdout.strip()


def wait_ready(port, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        connection = HTTPConnection("127.0.0.1", port, timeout=4)
        try:
            connection.request("GET", "/ready")
            if connection.getresponse().status == 200:
                return
        except OSError:
            pass
        finally:
            connection.close()
        time.sleep(2)
    raise RuntimeError(f"Readiness timeout on {port}")


def replace(path, expected, data):
    if path.is_symlink() or path.read_bytes() != expected:
        raise RuntimeError("Proxy configuration changed during release")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        shutil.copystat(path, tmp)
        os.chown(tmp, path.stat().st_uid, path.stat().st_gid)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def reload_proxy():
    run("nginx", "-t")
    run("systemctl", "reload", "nginx")
    time.sleep(2)


def drain(port):
    for _ in range(125):
        if not run("ss", "-Hnt", "state", "established", "sport", "=", f":{port}"):
            return
        time.sleep(1)
    raise RuntimeError(f"Traffic still active on {port}")


def update_app(tag):
    run("docker", "image", "tag", tag, IMAGE + ":latest")
    run(
        *COMPOSE,
        "up",
        "-d",
        "--no-deps",
        "--no-build",
        "--pull",
        "never",
        "--force-recreate",
        "app",
    )
    wait_ready(8001)
    if run(
        "docker", "inspect", "-f", "{{.Image}}", run(*COMPOSE, "ps", "-q", "app")
    ) != run("docker", "image", "inspect", "-f", "{{.Id}}", tag):
        raise RuntimeError("Unexpected app image")


def rollout(previous):
    revision = run("git", "rev-parse", "HEAD")
    if run("git", "status", "--porcelain") or run(
        "git", "diff", "--name-only", previous, revision, "--", "alembic", "migrations"
    ):
        raise RuntimeError("Review changed schema or working tree first")
    tag = f"{IMAGE}:release-{revision}"
    fallback = f"{IMAGE}:rollback-{previous}"
    if (
        run(
            "docker",
            "image",
            "inspect",
            "-f",
            '{{index .Config.Labels "org.opencontainers.image.revision"}}',
            tag,
        )
        != revision
    ):
        raise RuntimeError("Image revision mismatch")
    old_id = run(
        "docker", "inspect", "-f", "{{.Image}}", run(*COMPOSE, "ps", "-q", "app")
    )
    if old_id != run("docker", "image", "inspect", "-f", "{{.Id}}", fallback):
        raise RuntimeError("Save the running image as a rollback tag first")
    wait_ready(8001, 15)
    run("nginx", "-t")
    original = {path: path.read_bytes() for path in NGINX}
    if any(
        data.count(LIVE) != 1 or WARM in data or path.is_symlink()
        for path, data in original.items()
    ):
        raise RuntimeError("Unexpected proxy layout")
    if run("ss", "-Hlnt", "sport", "=", ":18001"):
        raise RuntimeError("Warm port already in use")
    preview = f"financialassistant-warm-{revision[:12]}"
    # Compose reads the project environment without passing credentials on the CLI.
    run("docker", "image", "tag", tag, IMAGE + ":latest")
    serving = False
    created = False
    try:
        run(
            *COMPOSE,
            "run",
            "-d",
            "--pull",
            "never",
            "--no-deps",
            "--name",
            preview,
            "-e",
            "FINASSIST_OPS_SOCKET=",
            "-p",
            "127.0.0.1:18001:8000",
            "app",
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--no-proxy-headers",
            "--no-access-log",
            "--lifespan",
            "off",
        )
        created = True
        wait_ready(18001)
        if run("docker", "inspect", "-f", "{{.Image}}", preview) != run(
            "docker", "image", "inspect", "-f", "{{.Id}}", tag
        ):
            raise RuntimeError("Unexpected warm image")
        print("Candidate ready", flush=True)
        touched = []
        try:
            for path, data in original.items():
                replace(path, data, data.replace(LIVE, WARM))
                touched.append(path)
            serving = True
            reload_proxy()
            drain(8001)
            wait_ready(18001, 10)
            print("Serving candidate, replacing app", flush=True)
            try:
                update_app(tag)
            except Exception:
                print("Restoring previous image", flush=True)
                update_app(fallback)
                raise
        finally:
            # Keep the candidate serving if both the release and rollback fail.
            wait_ready(8001, 20)
            for path in touched:
                data = original[path]
                replace(path, data.replace(LIVE, WARM), data)
            if serving:
                reload_proxy()
                drain(18001)
                serving = False
        print("Primary ready, original routing restored", flush=True)
    except Exception:
        if not serving:
            run("docker", "image", "tag", fallback, IMAGE + ":latest")
        raise
    finally:
        if created and not serving:
            run("docker", "stop", "-t", "20", preview)
            run("docker", "rm", preview)


if __name__ == "__main__":
    import sys

    with open("/run/lock/financialassistant-web-release.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rollout(sys.argv[1])
