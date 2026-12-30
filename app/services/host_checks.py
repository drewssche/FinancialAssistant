"""Private host timer requests. No HTTP route, worker credentials or Docker socket."""

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import socket

from app.services.operations_alert_service import observe


def process(message, settings, alerts):
    if message == {"check": "reports"}:
        from scripts.run_financial_reports import run

        result = run(settings, check_only=True)
        return "due" if result["status"] == "due" else "idle"
    if alerts is not None and isinstance(message, dict) and set(message) == {"sample"}:
        observe(alerts, message["sample"])
        return "recorded"
    raise ValueError("Unknown request")


@asynccontextmanager
async def host_checks(settings, alerts):
    address = os.environ.get("FINASSIST_OPS_SOCKET")
    if not address:
        yield
        return
    path = Path(address)
    if path.is_socket():
        # A live server must not be displaced during a rolling release.
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(1)
            try:
                client.connect(address)
            except ConnectionRefusedError:
                path.unlink()
            else:
                raise RuntimeError("Another app is already serving host checks")

    async def handle(reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 3)
            if not line:
                return
            reply = await asyncio.to_thread(process, json.loads(line), settings, alerts)
            writer.write((reply + "\n").encode())
            await writer.drain()
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "host_check_failed type=%s", type(exc).__name__
            )
        finally:
            writer.close()

    server = await asyncio.start_unix_server(
        handle, path=address, limit=4096, start_serving=False
    )
    path.chmod(0o600)
    identity = path.stat().st_ino
    async with server:
        await server.start_serving()
        try:
            yield
        finally:
            if path.is_socket() and path.stat().st_ino == identity:
                path.unlink()
