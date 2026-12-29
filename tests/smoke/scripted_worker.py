"""The real worker with scripted answers instead of an AI, for the browser test only."""

import asyncio
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, "/tests/integration")

from opsmind.models.gateway import ModelGateway
from opsmind.worker.main import work
from scripted import ScriptedProvider

logging.basicConfig(level="INFO")
asyncio.run(
    work(
        os.environ["OPSMIND_WORKER_DATABASE_URL"],
        os.environ["OPSMIND_READER_DATABASE_URL"],
        int(os.environ["OPSMIND_WORKER_LEASE_SECONDS"]),
        Path("/models"),
        ModelGateway(ScriptedProvider()),
    )
)
