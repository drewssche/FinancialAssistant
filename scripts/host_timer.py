"""Host-side stdlib client. Preserve the existing runner if the probe is unavailable."""

import json
import os
import socket


def request(message):
    path = os.environ.get("FINASSIST_OPS_SOCKET")
    if not path:
        return None
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(12)
            client.connect(path)
            client.sendall(json.dumps(message).encode() + b"\n")
            with client.makefile("rb") as stream:
                return stream.readline(32).strip().decode("ascii")
    except (OSError, UnicodeError):
        return None


def reports():
    if request({"check": "reports"}) == "idle":
        print("reports=idle")
        return
    os.execv(
        "/usr/bin/docker",
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "app",
            "python",
            "-m",
            "scripts.run_financial_reports",
        ],
    )


if __name__ == "__main__":
    reports()
