"""A stand-in for `codex` and `claude`, for tests. It calls no AI and no network.

    python fake_cli.py <codex|claude> <args the real program would get>

What it says is decided by `fake_state.json` beside it, and it leaves a record
of every start (its arguments and the *names* of the environment variables it
was given) in `fake_calls.jsonl`, which is how a test proves no API key reached
a child.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

def load(folder: Path) -> dict:
    try:
        return json.loads((folder / "fake_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(folder: Path, data: dict) -> None:
    (folder / "fake_state.json").write_text(json.dumps(data), encoding="utf-8")


def main() -> int:
    folder = Path(sys.argv[1])
    tool = sys.argv[2]
    args = sys.argv[3:]
    with open(folder / "fake_calls.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"tool": tool, "args": args, "env": sorted(os.environ),
                                 "path": os.environ.get("PATH", "")}) + "\n")
    state = load(folder)
    mine = state.get(tool, "out")

    if args == ["--version"]:
        print("codex-cli 0.154.0" if tool == "codex" else "2.1.333 (Claude Code)")
        return 0

    if tool == "codex" and args == ["login", "status"]:
        if mine == "ok":
            print("Logged in using ChatGPT", file=sys.stderr)
            return 0
        if mine == "api":
            print("API key configured - sk-proj-***********abcd", file=sys.stderr)
            print("Authentication is checked when you send a request.", file=sys.stderr)
            return 0
        print("Not logged in", file=sys.stderr)
        return 1

    if tool == "claude" and args[:2] == ["auth", "status"]:
        if mine == "ok":
            print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty",
                              "email": "student@example.com", "orgName": "Example Org",
                              "subscriptionType": "pro"}))
            return 0
        if mine == "api":
            print(json.dumps({"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty"}))
            return 0
        print(json.dumps({"loggedIn": False, "authMethod": "none", "apiProvider": "firstParty"}))
        return 1

    if tool == "codex" and args == ["login"]:
        sys.stderr.write("Starting local login server on http://localhost:1455.\n"
                         "If your browser did not open, navigate to this URL to authenticate:\n\n"
                         "https://auth.openai.com/oauth/authorize?client_id=fake&state=abc\n\n")
        sys.stderr.flush()
        deadline = time.time() + 30
        while time.time() < deadline:
            if (folder / "finish_codex").exists():
                state["codex"] = "ok"
                save(folder, state)
                print("Successfully logged in", file=sys.stderr)
                return 0
            time.sleep(0.05)
        print("Error logging in: timed out", file=sys.stderr)
        return 1

    if tool == "claude" and args == ["auth", "login"]:
        sys.stdout.write("Opening browser to sign in…\n"
                         "If the browser didn't open, visit:\n"
                         "https://claude.com/cai/oauth/authorize?code=true&client_id=fake\n"
                         "Paste code here if prompted > ")
        sys.stdout.flush()
        line = sys.stdin.readline().strip()
        if not line:
            return 1
        (folder / "claude_code_received").write_text(line, encoding="utf-8")
        state["claude"] = "ok"
        save(folder, state)
        print("\nLogin successful")
        return 0

    print(f"fake {tool}: unexpected arguments {args}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
