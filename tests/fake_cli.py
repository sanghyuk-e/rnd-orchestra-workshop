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
        # "expired": what the real one says about a login whose refresh token has
        # run out -- it reads the stored file and never asks the server.
        if mine in ("ok", "expired"):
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

    if tool == "codex" and args[:1] == ["exec"]:
        if mine == "expired":
            print(json.dumps({"type": "thread.started", "thread_id": "fake-thread"}))
            print(json.dumps({"type": "error", "message": CODEX_EXPIRED}))
            print(f"ERROR: {CODEX_EXPIRED}", file=sys.stderr)
            return 1
        return codex_exec(folder, state, args)

    if tool == "codex" and args == ["app-server"]:
        return codex_app_server(mine)

    if tool == "claude" and args == ["--help"]:
        print("Usage: claude [options] [command] [prompt]\n  -p, --print  Print response and exit")
        if state.get("claude_help_no_bare"):
            print("  --no-bare  Read the subscription login even where --bare is the default")
        return 0

    if tool == "claude" and args[:1] == ["-p"]:
        return claude_print(folder, state, args)

    print(f"fake {tool}: unexpected arguments {args}", file=sys.stderr)
    return 2


# --- answering a prompt (no AI: the reply is whatever the test put in fake_state.json) ---

CODEX_USAGE = {"input_tokens": 10453, "cached_input_tokens": 9088, "output_tokens": 5, "reasoning_output_tokens": 0}
CODEX_LIMIT = ("You've hit your usage limit. Upgrade to Plus to continue using Codex "
               "(https://chatgpt.com/explore/plus), or try again at 9:00 AM.")
CLAUDE_LIMIT = "You've hit your session limit · resets 5:20pm (Asia/Seoul)"


CODEX_EXPIRED = ("Your access token could not be refreshed because your refresh token has expired. "
                 "Please log out and sign in again.")


def codex_app_server(mine: str) -> int:
    """`codex app-server`: newline-delimited JSON on stdin and stdout, as rust-v0.174.0 speaks it."""
    for raw in sys.stdin:
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        if message.get("id") == 1:
            if message.get("method") != "initialize":
                print(json.dumps({"id": 1, "error": {"code": -32600, "message": "Not initialized"}}), flush=True)
                continue
            print(json.dumps({"id": 1, "result": {"userAgent": "fake", "codexHome": "/x", "platformFamily": "unix",
                                                   "platformOs": "macos"}}), flush=True)
        elif message.get("id") == 2 and message.get("method") == "account/read":
            if mine == "ok":
                account = {"type": "chatgpt", "email": "student@example.com", "planType": "free"}
            else:
                account = None  # refreshed and refused for good, or never logged in
            print(json.dumps({"id": 2, "result": {"account": account, "requiresOpenaiAuth": True}}), flush=True)
    return 0


def _value_after(args: list[str], flag: str) -> str | None:
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else None


def _keep_input(folder: Path, name: str, text: str) -> None:
    (folder / name).write_text(text, encoding="utf-8")


def codex_exec(folder: Path, state: dict, args: list[str]) -> int:
    prompt = sys.stdin.buffer.read().decode("utf-8")  # the parent writes UTF-8 whatever the locale
    _keep_input(folder, "codex_stdin.txt", prompt)
    schema_file = _value_after(args, "--output-schema")
    if schema_file:
        _keep_input(folder, "codex_schema.json", Path(schema_file).read_text(encoding="utf-8"))
    mode = state.get("codex_exec", "ok")
    reply = json.dumps(state.get("reply", {}), ensure_ascii=False)
    if mode == "sleep":
        time.sleep(60)
    out = [{"type": "thread.started", "thread_id": "fake-thread"}, {"type": "turn.started"}]
    if mode == "limit":
        out.append({"type": "error", "message": CODEX_LIMIT})
        out.append({"type": "turn.failed", "error": {"message": CODEX_LIMIT}})
        for event in out:
            print(json.dumps(event))
        return 1
    if mode == "login":
        print("Error: 401 Unauthorized. Please run `codex login`.", file=sys.stderr)
        return 1
    if mode == "action":
        out.append({"type": "item.completed",
                    "item": {"type": "command_execution", "command": "ls", "status": "completed"}})
    out.append({"type": "item.completed", "item": {"type": "agent_message", "text": reply}})
    out.append({"type": "turn.completed", "usage": CODEX_USAGE})
    for event in out:
        print(json.dumps(event))  # ASCII: a Windows console encoding cannot print Korean
    last = _value_after(args, "-o")
    if last:
        Path(last).write_text(reply, encoding="utf-8")
    return 0


def claude_print(folder: Path, state: dict, args: list[str]) -> int:
    prompt = sys.stdin.buffer.read().decode("utf-8")  # the parent writes UTF-8 whatever the locale
    _keep_input(folder, "claude_stdin.txt", prompt)
    schema = _value_after(args, "--json-schema")
    if schema:
        _keep_input(folder, "claude_schema.json", schema)
    mode = state.get("claude_p", "ok")
    reply = state.get("reply", {})
    usage = {"input_tokens": 12, "cache_creation_input_tokens": 3000, "cache_read_input_tokens": 9000,
             "output_tokens": 400}
    result: dict = {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 1200,
                    "num_turns": 1, "session_id": "fake", "total_cost_usd": 0.01, "usage": usage}
    if mode == "sleep":
        time.sleep(60)
    if mode == "ok":
        result["result"] = ""
        result["structured_output"] = reply
    elif mode == "no_structured":
        result["result"] = "Here it is:\n```json\n" + json.dumps(reply) + "\n```"
    elif mode in ("limit", "bare_login", "max_structured"):
        said = {"limit": CLAUDE_LIMIT, "bare_login": "Invalid API key · Please run /login",
                "max_structured": ""}[mode]
        subtype = "error_max_structured_output_retries" if mode == "max_structured" else "error_during_execution"
        result.update(subtype=subtype, is_error=True, result=said)
        print(json.dumps(result))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
