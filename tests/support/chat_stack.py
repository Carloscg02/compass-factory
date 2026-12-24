"""Chat service with the scripted agent, for the browser tests: chat_stack.py PORT DATA_DIR."""

import os
import sys
from pathlib import Path

import uvicorn
from chat import build_engine

from compass_factory.adapters.chat_service import create_chat_app
from compass_factory.core.chat import ChatLimits

port, data_dir = int(sys.argv[1]), Path(sys.argv[2])
app = create_chat_app(
    lambda: build_engine(data_dir, ChatLimits(max_live=2)), os.environ["COMPASS_CHAT_TOKEN"]
)
uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
