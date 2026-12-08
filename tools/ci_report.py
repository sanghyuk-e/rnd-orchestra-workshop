"""What an install cost: seconds per step and megabytes per folder.

    python tools/ci_report.py <app home> <install log> [received bytes]

Printed, and appended to the GitHub Actions run summary when there is one.
Standard library only, so the app's own interpreter can run it.
"""

from __future__ import annotations

import os
import platform
import re
import sys
from pathlib import Path


def folder_mb(path: Path) -> float:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            item = Path(root) / name
            try:
                if not item.is_symlink():
                    total += item.stat().st_size
            except OSError:
                pass
    return total / (1 << 20)


def main() -> int:
    home = Path(sys.argv[1]).expanduser()
    raw = Path(sys.argv[2]).read_bytes()
    # Windows PowerShell 5.1's Tee-Object writes UTF-16 with a byte-order mark.
    log = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", errors="replace")
    received = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else None

    lines = [f"## Install on {platform.system()} {platform.machine()}", ""]
    times = re.findall(r"\[time\] (\w+) ([\d.,]+)s", log)
    lines += ["| step | seconds |", "| --- | ---: |"]
    lines += [f"| {name} | {value} |" for name, value in times]
    lines += ["", "| folder | MB on disk |", "| --- | ---: |"]
    parts = ["bin", "python", "cache", ".venv", "app", "tools"]
    for name in parts:
        if (home / name).exists():
            lines.append(f"| {name} | {folder_mb(home / name):.0f} |")
    lines.append(f"| **app folder, all** | {folder_mb(home):.0f} |")
    user = Path.home()
    for label, path in (("claude (~/.local/share/claude)", user / ".local" / "share" / "claude"),
                        ("claude (~/.local/bin)", user / ".local" / "bin")):
        if path.exists():
            lines.append(f"| {label} | {folder_mb(path):.0f} |")
    if received is not None:
        lines += ["", f"Bytes received on the network during the install: **{received / (1 << 20):.0f} MB** "
                      "(the whole machine's traffic, so an upper bound)."]
    text = "\n".join(lines) + "\n"
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
