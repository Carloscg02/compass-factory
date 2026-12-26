"""Chat service with the scripted agent, for the browser tests: chat_stack.py PORT DATA_DIR."""

import os
import sys
from dataclasses import replace
from pathlib import Path

import uvicorn
from chat import build_engine
from installed import account

from compass_factory.adapters import chat_service, chat_work
from compass_factory.core.chat import ChatLimits

port, data_dir = int(sys.argv[1]), Path(sys.argv[2])
# The push service of these tests is on this machine.
chat_service.known_service = lambda endpoint: endpoint.startswith("http://127.0.0.1:")
chat_work.MIN_FREE = 0  # The disk of whoever runs the tests may be small.
paid = bool(os.environ.get("CHAT_PAID"))
accounts = {name: account(data_dir, name) for name in ("claude", "agy")} if paid else {}


def build():
    engine = build_engine(data_dir, ChatLimits(max_live=2, seen_grace=2))
    if paid:
        codex = replace(engine.agents["fake"], name="codex", label="Codex", billed=lambda: True)
        engine.agents["codex"] = codex
    for name, mine in accounts.items():
        engine.agents[name] = mine.agent.agent(mine.folder, mine.home)
    return engine


app = chat_service.create_chat_app(
    build,
    os.environ["COMPASS_CHAT_TOKEN"],
    data_dir / "push-key.pem",
    accounts,
)
uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
