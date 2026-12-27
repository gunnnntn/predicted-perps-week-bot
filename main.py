#!/usr/bin/env python3
"""Sandbox entrypoint for predicted-perps-week-01.

The grader runs this offline and scores only /output/PREDICTED.json,
so the whole job here is a byte-exact copy of the bind receipt file.
The live trading bot is bot.py; it runs on the entrant's own machine.
"""

import os
import shutil
import sys


def find_source():
    """Locate PREDICTED.json, preferring the sandbox mount at /bot."""
    candidates = ["/bot/PREDICTED.json"]
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR")
    if bot_dir:
        candidates.append(os.path.join(bot_dir, "PREDICTED.json"))
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(here, "PREDICTED.json"))
    candidates.append(os.path.join(os.getcwd(), "PREDICTED.json"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def main():
    source = find_source()
    if source is None:
        print("PREDICTED.json not found", file=sys.stderr)
        return 1
    # Absolute destination: the sandbox reads exactly this path.
    # MAKEFUN_OUTPUT_DIR only exists so local tests can redirect it;
    # the graded run leaves it unset and writes /output/PREDICTED.json.
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, "PREDICTED.json")
    with open(source, "rb") as fh:
        payload = fh.read()
    with open(dest, "wb") as fh:
        fh.write(payload)
    print("copied %s -> %s (%d bytes)" % (source, dest, len(payload)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
