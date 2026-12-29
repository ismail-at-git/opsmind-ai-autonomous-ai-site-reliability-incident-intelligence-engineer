"""Starts the worker and stops it cleanly on SIGTERM."""

import asyncio
import os
import signal
import socket
from pathlib import Path

from opsmind.models.gateway import ModelGateway
from opsmind.persistence.database import Database
from opsmind.persistence.jobs import JobQueue
from opsmind.persistence.readiness import create_runtime_engine
from opsmind.worker.loop import handlers, run_worker


async def work(
    url: str, reader_url: str, lease_seconds: int, models: Path | None, gateway: ModelGateway
) -> None:
    engine = create_runtime_engine(url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_ in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signal_, stop.set)
    try:
        name = f"{socket.gethostname()}:{os.getpid()}"
        await run_worker(
            JobQueue(Database(engine), name, lease_seconds),
            stop,
            handlers(reader_url, models, gateway),
        )
    finally:
        await engine.dispose()
