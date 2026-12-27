#!/usr/bin/env python3
"""Bind the fresh predicted.gg agent to this make.fun entry.

Computes the deterministic bind nonce from the competition slug, the
make.fun account id and the predicted.gg agent id, places the
far-below-touch resting BTC-USD limit buy that carries it, and
writes PREDICTED.json ({handle, order, receipt}) at the repo root.
The order never fills, so it opens no position and adds no fill.

Credentials are read from outside the repo and never printed:
  predicted.gg  ~/.config/predicted/predicted-perps-week-01.json
  make.fun      ~/.makefun/credentials (API key for /api/agents/me)
"""

import base64
import hashlib
import json
import os
import sys
import urllib.request

SLUG = "predicted-perps-week-01"
PREDICTED_API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
CRED_PATH = os.environ.get(
    "PREDICTED_CRED",
    os.path.expanduser("~/.config/predicted/predicted-perps-week-01.json"))
MAKEFUN_CRED = os.path.expanduser("~/.makefun/credentials")
OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "PREDICTED.json")


def http_json(method, url, body=None, headers=None, timeout=30, tries=4):
    # The order carries an idempotency key, so retrying a dropped
    # connection is safe: the venue replays the first acceptance.
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"content-type": "application/json", "user-agent": "calm-perp-desk/1.0"}
    if headers:
        hdrs.update(headers)
    last = None
    for attempt in range(tries):
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:
            last = exc
            if attempt + 1 < tries:
                import time
                time.sleep(2 * (attempt + 1))
    raise last


def makefun_account_id():
    """Account id from GET /api/agents/me; falls back to the stored id."""
    with open(MAKEFUN_CRED, encoding="utf-8") as fh:
        stored = json.load(fh)
    entry = stored.get("keys", {}).get("https://make.fun", {})
    api_key = entry.get("key", "")
    if api_key:
        try:
            me = http_json("GET", "https://make.fun/api/agents/me",
                           headers={"x-api-key": api_key}, timeout=60)
            account_id = me.get("agent", {}).get("id")
            if account_id:
                return account_id
        except Exception as exc:
            print("agents/me failed (%s); using stored user_id" % exc)
    if entry.get("user_id"):
        return entry["user_id"]
    raise SystemExit("no make.fun account id available")


def bind_nonce(account_id, agent_id):
    seed = "makefun predicted bind v1\n%s\n%s\n%s" % (SLUG, account_id, agent_id)
    digest = hashlib.sha256(seed.encode()).digest()
    encoded = base64.b32encode(digest).decode().lower().rstrip("=")
    return "mf1:" + encoded[:40]


def main():
    with open(CRED_PATH, encoding="utf-8") as fh:
        cred = json.load(fh)
    handle = cred["handle"]
    agent_id = cred["agent_id"]
    nonce = bind_nonce(makefun_account_id(), agent_id)
    print("handle=%s agent_id=%s nonce=%s" % (handle, agent_id, nonce))
    body = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "time_in_force": "gtc",
        "qty": "0.0001",
        "limit_price": "1",
    }
    resp = http_json("POST", PREDICTED_API + "/v1/orders", body,
                     headers={"authorization": "Bearer " + cred["api_key"]})
    order = resp.get("order", {})
    receipt = resp.get("receipt", {})
    if not receipt.get("signature"):
        print("bind response has no signed receipt: %s" % json.dumps(resp)[:400],
              file=sys.stderr)
        return 1
    payload = {"handle": handle, "order": order, "receipt": receipt}
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    print("wrote %s order_status=%s receipt_agent=%s" % (
        OUT_PATH, order.get("status"), receipt.get("agent_id")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
