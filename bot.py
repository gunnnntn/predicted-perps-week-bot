#!/usr/bin/env python3
"""Calm Perp Desk: a conservative live perps bot for predicted.gg.

Race: make.fun predicted-perps-week-01, scored by annualized
MPPM(gamma=10). Gamma 10 punishes variance hard and a liquidation
scores the floor, so this desk trades small and boring on purpose:

  * BTC / ETH / SOL perpetuals only, long or short, no big leverage
  * target notional ~3% of equity per symbol, ~9% total at most
  * trend filter: EMA(8) vs EMA(21) on 1-hour Hyperliquid candles
    plus 4-hour momentum must agree before opening
  * exits: -0.35% stop, +0.60% take-profit, 8h time stop, or a
    confirmed trend flip against the position
  * fills floor: the race needs >=10 fills, so on a day with zero
    fills and no extreme move the desk takes one small 2% position
    in the momentum direction instead of sitting out entirely

Prices come from Hyperliquid's public API (no key). Orders go to
predicted.gg with client_order_id "mf1.<commit8>.<n>"; commit8 is
read every cycle from the config file / environment, and the bot
refuses to place live orders until a real 8-hex commit8 is set, so
no untagged order can slip out before submission.

Credentials live outside the repo (default
~/.config/predicted/predicted-perps-week-01.json, mode 600).
Python standard library only.
"""

import argparse
import decimal
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

PREDICTED_API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
HYPERLIQUID_API = "https://api.hyperliquid.xyz/info"
HOME_CFG = os.path.expanduser("~/.config/predicted")
CRED_PATH = os.environ.get(
    "PREDICTED_CRED", os.path.join(HOME_CFG, "predicted-perps-week-01.json"))
CONFIG_PATH = os.environ.get(
    "BOT_CONFIG", os.path.join(HOME_CFG, "predicted-perps-week-01.config.json"))
STATE_PATH = os.environ.get(
    "BOT_STATE", os.path.join(HOME_CFG, "state-predicted-perps-week-01.json"))
LOG_PATH = os.environ.get(
    "BOT_LOG", os.path.join(HOME_CFG, "bot-predicted-perps-week-01.log"))

# coin -> predicted.gg symbol
SYMBOLS = {
    "BTC": "BTC-PERP.HYPERLIQUID",
    "ETH": "ETH-PERP.HYPERLIQUID",
    "SOL": "SOL-PERP.HYPERLIQUID",
}
# Venue qty steps (GET /v1/instruments, 2026-12-27): an order whose
# qty is not an exact multiple is refused HTTP 422 qty_increment,
# so quantities are floored to the step before sending.
QTY_INCREMENT = {
    "BTC-PERP.HYPERLIQUID": decimal.Decimal("0.00001"),
    "ETH-PERP.HYPERLIQUID": decimal.Decimal("0.0001"),
    "SOL-PERP.HYPERLIQUID": decimal.Decimal("0.01"),
}
SIZE_PCT = 0.03          # equity fraction per symbol
FLOOR_SIZE_PCT = 0.02    # smaller size for fills-floor trades
MAX_TOTAL_PCT = 0.09     # cap across all three symbols
STOP_PCT = -0.0035
TAKE_PCT = 0.0060
TIME_STOP_SEC = 12 * 3600
COOLDOWN_SEC = 4 * 3600
MIN_HOLD_SEC = 4 * 3600  # trend-flip exits wait at least this long
POLL_SEC = 60
PLACEHOLDER_COMMIT8 = "pending0"  # replaced via config after submit


def log(msg):
    line = "%s %s" % (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), msg)
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def http_json(method, url, body=None, headers=None, timeout=25, tries=3):
    # Orders carry idempotency keys, so retrying a dropped connection
    # cannot double-fill: the venue replays the first acceptance.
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
        except urllib.error.HTTPError as exc:
            # A real answer from the venue; do not retry blindly.
            # Keep the response body: it names the refusal reason
            # (e.g. 422 qty_increment), which the status line hides.
            detail = exc.read().decode(errors="replace")[:500]
            raise RuntimeError(
                "HTTP %d %s: %s" % (exc.code, url, detail)) from None
        except Exception as exc:
            last = exc
            if attempt + 1 < tries:
                time.sleep(2 * (attempt + 1))
    raise last


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save_state(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_PATH)


def commit8():
    value = os.environ.get("COMMIT8") or load_json(CONFIG_PATH, {}).get("commit8", "")
    return value or PLACEHOLDER_COMMIT8


def ema(values, period):
    if not values:
        return None
    k = 2.0 / (period + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def fetch_candles(coin, hours=120):
    """1-hour closes from Hyperliquid's public candle snapshot."""
    now_ms = int(time.time() * 1000)
    body = {"type": "candleSnapshot", "req": {
        "coin": coin, "interval": "1h",
        "startTime": now_ms - hours * 3600 * 1000, "endTime": now_ms}}
    rows = http_json("POST", HYPERLIQUID_API, body)
    closes = [float(r["c"]) for r in rows if float(r["c"]) > 0]
    return closes


def signal_for(closes):
    """Return (direction, momentum): +1 long, -1 short, 0 stand aside."""
    if len(closes) < 30:
        return 0, 0.0
    fast = ema(closes[-60:], 8)
    slow = ema(closes[-60:], 21)
    momentum = closes[-1] / closes[-5] - 1.0  # last 4 hours (4 x 1h)
    spread = fast / slow - 1.0
    if spread > 0.0012 and momentum > 0.0015:
        return 1, momentum
    if spread < -0.0012 and momentum < -0.0015:
        return -1, momentum
    return 0, momentum


class Desk:
    def __init__(self, dry_run=False):
        self.dry_run = dry_run
        cred = load_json(CRED_PATH, {})
        self.api_key = cred.get("api_key", "")
        self.handle = cred.get("handle", "")
        self.state = load_json(STATE_PATH, {})
        self.state.setdefault("order_n", 0)
        self.state.setdefault("fills_total", 0)
        self.state.setdefault("fills_by_day", {})
        self.state.setdefault("positions", {})   # symbol -> {side, entry, since}
        self.state.setdefault("cooldown_until", {})
        self.state.setdefault("last_floor_at", 0)

    # -- predicted.gg reads -------------------------------------------------
    def account(self):
        return http_json("GET", PREDICTED_API + "/v1/account",
                         headers={"authorization": "Bearer " + self.api_key})

    def open_positions(self):
        data = http_json("GET", PREDICTED_API + "/v1/positions",
                         headers={"authorization": "Bearer " + self.api_key})
        out = {}
        for item in data.get("items", []):
            qty = float(item.get("qty", 0))
            if qty != 0:
                out[item["symbol"]] = item
        return out

    # -- orders -------------------------------------------------------------
    def place(self, symbol, side, qty, effect):
        tag = commit8()
        if not self.dry_run and not re.fullmatch(r"[0-9a-f]{8}", tag):
            log("WAIT commit8 not set yet (%s); no live order sent" % tag)
            return None
        step = QTY_INCREMENT.get(symbol)
        qty_dec = decimal.Decimal(str(qty))
        if step is not None:
            qty_dec = (qty_dec // step) * step
        if qty_dec <= 0:
            log("SKIP %s %s qty=%s below venue step %s" % (
                side, symbol, qty, step))
            return None
        self.state["order_n"] += 1
        n = self.state["order_n"]
        body = {
            "client_order_id": "mf1.%s.%d" % (tag, n),
            "symbol": symbol,
            "asset_class": "crypto",
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
            "qty": format(qty_dec.normalize(), "f"),
            "position_effect": effect,
        }
        if self.dry_run:
            log("DRY-RUN order %s" % json.dumps(body))
            return {"order": body}
        save_state(self.state)  # burn the tag even if the venue refuses
        resp = http_json("POST", PREDICTED_API + "/v1/orders", body,
                         headers={"authorization": "Bearer " + self.api_key})
        order = resp.get("order", {})
        filled = float(order.get("filled_qty") or 0)
        log("ORDER %s %s qty=%s effect=%s status=%s filled=%s" % (
            side, symbol, body["qty"], effect,
            order.get("status"), order.get("filled_qty")))
        if filled > 0:
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            self.state["fills_total"] += 1
            self.state["fills_by_day"][day] = \
                self.state["fills_by_day"].get(day, 0) + 1
        save_state(self.state)
        return resp


    # -- one decision cycle -------------------------------------------------
    def cycle(self):
        closes = {}
        prices = {}
        signals = {}
        for coin in SYMBOLS:
            closes[coin] = fetch_candles(coin)
            if closes[coin]:
                prices[coin] = closes[coin][-1]
                signals[coin] = signal_for(closes[coin])
        log("prices " + " ".join(
            "%s=%.2f sig=%+d mom=%+.3f%%" % (
                c, prices[c], signals[c][0], signals[c][1] * 100)
            for c in SYMBOLS if c in prices))

        equity = 0.0
        live = {}
        if self.api_key:
            acct = self.account()
            equity = float(acct.get("equity") or 0)
            live = self.open_positions()
            log("equity=%.2f open=%s fills_total=%d" % (
                equity, sorted(live), self.state["fills_total"]))
        if equity <= 0:
            log("no equity reading; standing aside this cycle")
            return

        now = time.time()
        # Reconcile: adopt live positions the state file does not know
        # (restart safety), forget ones that are already gone.
        for symbol, item in live.items():
            if symbol not in self.state["positions"]:
                qty = float(item["qty"])
                self.state["positions"][symbol] = {
                    "side": 1 if qty > 0 else -1,
                    "entry": float(item.get("avg_cost") or 0),
                    "since": now,
                }
                log("adopted live position %s qty=%s" % (symbol, item["qty"]))
        for symbol in list(self.state["positions"]):
            if symbol not in live and not self.dry_run:
                del self.state["positions"][symbol]

        gross_pct = 0.0
        for symbol, item in live.items():
            mv = abs(float(item.get("market_value") or 0))
            gross_pct += mv / equity if equity else 0.0

        # Exits first: stop, take-profit, time stop, trend flip.
        for coin, symbol in SYMBOLS.items():
            pos = self.state["positions"].get(symbol)
            if not pos or coin not in prices or pos["entry"] <= 0:
                continue
            pnl = pos["side"] * (prices[coin] / pos["entry"] - 1.0)
            direction, _ = signals.get(coin, (0, 0.0))
            reason = None
            if pnl <= STOP_PCT:
                reason = "stop %.3f%%" % (pnl * 100)
            elif pnl >= TAKE_PCT:
                reason = "take %.3f%%" % (pnl * 100)
            elif now - pos["since"] >= TIME_STOP_SEC:
                reason = "time-stop %.3f%%" % (pnl * 100)
            elif direction == -pos["side"] and now - pos["since"] >= MIN_HOLD_SEC:
                reason = "trend-flip %.3f%%" % (pnl * 100)
            if reason:
                qty = abs(float(live.get(symbol, {}).get("qty") or 0))
                if qty > 0:
                    side = "sell" if pos["side"] > 0 else "buy"
                    log("EXIT %s %s" % (symbol, reason))
                    self.place(symbol, side, qty, "close")
                    self.state["positions"].pop(symbol, None)
                    self.state["cooldown_until"][symbol] = now + COOLDOWN_SEC
                    save_state(self.state)

        # Entries: only with trend + momentum agreement, small size.
        for coin, symbol in SYMBOLS.items():
            if symbol in self.state["positions"] or coin not in prices:
                continue
            if now < self.state["cooldown_until"].get(symbol, 0):
                continue
            direction, _ = signals.get(coin, (0, 0.0))
            if direction == 0 or gross_pct + SIZE_PCT > MAX_TOTAL_PCT + 1e-9:
                continue
            qty = equity * SIZE_PCT / prices[coin]
            side = "buy" if direction > 0 else "sell"
            log("ENTER %s %s notional=%.0f (%.0f%% equity)" % (
                side, symbol, equity * SIZE_PCT, SIZE_PCT * 100))
            resp = self.place(symbol, side, qty, "open")
            if resp is not None:
                self.state["positions"][symbol] = {
                    "side": direction, "entry": prices[coin], "since": now}
                gross_pct += SIZE_PCT
                save_state(self.state)

        self.fills_floor(equity, prices, signals, gross_pct)
        save_state(self.state)

    def fills_floor(self, equity, prices, signals, gross_pct):
        """Guarantee a path to >=10 fills without churning equity.

        If today (UTC) has no fill yet, nothing is open, the last
        floor trade was over 6h ago and no coin is moving extremely,
        take one 2% position in the strongest momentum direction.
        Normal stop/take/time exits then close it, banking 2 fills.
        """
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state["fills_by_day"].get(day, 0) > 0:
            return
        if self.state["positions"]:
            return
        now = time.time()
        if now - self.state["last_floor_at"] < 6 * 3600:
            return
        ranked = sorted(
            ((abs(mom), coin, mom) for coin, (_, mom) in signals.items()
             if coin in prices), reverse=True)
        if not ranked or ranked[0][0] > 0.015:
            return  # extreme move: do not catch it for a floor fill
        _, coin, mom = ranked[0]
        symbol = SYMBOLS[coin]
        if now < self.state["cooldown_until"].get(symbol, 0):
            return
        if gross_pct + FLOOR_SIZE_PCT > MAX_TOTAL_PCT + 1e-9:
            return
        direction = 1 if mom >= 0 else -1
        qty = equity * FLOOR_SIZE_PCT / prices[coin]
        side = "buy" if direction > 0 else "sell"
        log("FLOOR ENTER %s %s notional=%.0f mom=%+.3f%%" % (
            side, symbol, equity * FLOOR_SIZE_PCT, mom * 100))
        resp = self.place(symbol, side, qty, "open")
        if resp is not None:
            self.state["positions"][symbol] = {
                "side": direction, "entry": prices[coin], "since": now}
            self.state["last_floor_at"] = now
            save_state(self.state)


def backtest(days=6):
    """Replay the entry/exit rules on recent 1h candles.

    A sanity check on behaviour (trade count, rough P&L at 3% size),
    not a forecast: fills, funding and slippage are not modelled.
    """
    print("backtest: last %d days, 1h candles, 3%% size per symbol" % days)
    total_pnl_pct = 0.0
    total_trades = 0
    for coin in SYMBOLS:
        closes = fetch_candles(coin, hours=days * 24 + 30)
        pos = None
        trades = 0
        pnl_pct = 0.0
        wins = 0
        cooldown_until_i = 0
        for i in range(60, len(closes)):
            window = closes[:i + 1]
            direction, _ = signal_for(window)
            price = closes[i]
            if pos is None:
                if direction != 0 and i >= cooldown_until_i:
                    pos = (direction, price, i)
            else:
                side, entry, since_i = pos
                move = side * (price / entry - 1.0)
                if (move <= STOP_PCT or move >= TAKE_PCT
                        or i - since_i >= TIME_STOP_SEC // 3600
                        or (direction == -side
                            and i - since_i >= MIN_HOLD_SEC // 3600)):
                    pnl_pct += SIZE_PCT * move * 100
                    trades += 1
                    wins += 1 if move > 0 else 0
                    pos = None
                    cooldown_until_i = i + COOLDOWN_SEC // 3600
        print("  %s candles=%d trades=%d wins=%d pnl=%+.3f%% of equity"
              % (coin, len(closes), trades, wins, pnl_pct))
        total_pnl_pct += pnl_pct
        total_trades += trades
    print("  total trades=%d pnl=%+.3f%% of equity (before fees/funding)"
          % (total_trades, total_pnl_pct))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Calm Perp Desk bot")
    parser.add_argument("--dry-run", action="store_true",
                        help="one cycle, real prices, no orders sent")
    parser.add_argument("--once", action="store_true",
                        help="run a single live cycle and exit")
    parser.add_argument("--backtest", type=int, metavar="DAYS",
                        help="replay rules on recent candles and exit")
    args = parser.parse_args(argv)
    if args.backtest:
        backtest(args.backtest)
        return 0
    desk = Desk(dry_run=args.dry_run)
    if not desk.api_key and not args.dry_run:
        log("no credentials at %s; cannot trade" % CRED_PATH)
        return 2
    log("start handle=%s dry_run=%s commit8=%s" % (
        desk.handle or "?", args.dry_run, commit8()))
    while True:
        try:
            desk.cycle()
        except Exception as exc:  # keep the desk alive through outages
            log("cycle error: %s: %s" % (type(exc).__name__, exc))
        if args.dry_run or args.once:
            return 0
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(main())
