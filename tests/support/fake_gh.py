#!/usr/bin/python3
"""A GitHub with one pull request at most. It writes down what it is asked for."""

import json
import os
import sys
from pathlib import Path

state, args = Path(os.environ["FAKE_GH"]), sys.argv[1:]
with open(state / "asked", "a") as file:
    file.write(json.dumps(args) + "\n")
known = state / "pr.json"
if (state / "caido").exists():
    sys.exit("HTTP 401: Bad credentials SECRETO")
if args[:2] == ["pr", "view"]:
    if not known.exists():
        sys.exit("no pull requests found")
    print(known.read_text())
elif args[:2] == ["pr", "create"]:
    url = "https://github.com/alguien/demo/pull/7"
    known.write_text(json.dumps({"url": url, "isDraft": False, "state": "OPEN"}))
    print(url)
elif args[:2] != ["pr", "edit"]:
    sys.exit(f"unexpected {args}")
