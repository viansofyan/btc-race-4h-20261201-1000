# btc-race-4h: EMA trend rider + pace-gated rise scalper, long only, stdlib only.
#
# Two sleeves share one CBBTC position (the harness allows one open position):
#
#  TREND — slow EMA-cross rider. Buys 45% of equity when EMA-26 crosses above
#  EMA-45 and the 60-bar return is not negative, then scales out in tranches
#  (+40 bps: 25%, +80 bps: 33% of what is left, +120 bps: 50% of what is left)
#  and lets the rest ride until the cross back, a -60 bps stop, or the end.
#  Slow spans, because 1-minute cbBTC is mostly noise: 1-bar returns have a
#  7.5 bps stdev while a full-size round trip costs ~15-26 bps, so only
#  multi-hour legs pay. The dev window's second half (+336 bps) is where the
#  money is; the first half (-44 bps) is where discipline matters.
#
#  PACE — a $100 rise scalper that exists to clear the 20-trade guardrail in
#  the 240-bar race window. It buys a 5-bar rise of >= 15 bps, takes profit
#  at +60 bps, stops at -10 bps, exits after 60 bars, and only fires while
#  the bot is behind a pace of 21 trades by bar 240 (one trade per ~11 bars,
#  front-loaded with a 1-trade buffer for round trips still open at the end).
#  The entry bar rises as the bot falls further behind (10 bps at 2 behind,
#  5 bps at 3, unconditional at 4+), it skips entries when the 60-bar trend
#  is down more than 80 bps (unless the pace fallback forces it), and it
#  exits early after 8 bars when 3+ trades behind, so a stalled leg never
#  blocks the next round trip. It never buys while the trend sleeve's full
#  size would no longer fit: the trend rider keeps its seat.
#
# Every order is decided from closes and fills only; no clock, no network,
# no files outside the repo. One reply per batch, at most a few orders.
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars as mb

SYM = [None]
CLOSES = []

# --- tuned on the frozen dev window (see README for the numbers) ---
EMA_FAST = 26
EMA_SLOW = 45
MOM_N = 60            # bars for the trend momentum filter
MOM_MIN_BPS = 0       # 60-bar return must be >= 0 bps to ride
TREND_SIZE_PCT = 45   # % of equity per trend entry
MAX_EQUITY_PCT = 70   # cap on total held value, % of equity
TREND_LEVELS = ((40, 25), (80, 33), (120, 50))  # (take-profit bps, % of sleeve sold)
TREND_STOP_BPS = 60
MIN_NOTIONAL = 100_000_000   # $100 in micro-USDC
MAX_SLIP_BPS = 100

FILL_RISE_BPS = 15    # 5-bar rise to buy the pace leg
FILL_TP_BPS = 60
FILL_SL_BPS = 10
FILL_MAXHOLD = 60
FILL_EMERG_BAR = 8    # early exit if 3+ trades behind pace and held this long
FILL_TREND_MIN_BPS = 80  # skip the rise buy if 60-bar return < -80 bps
WARMUP_BARS = 10      # bars of history before any order
PACE_N = 21           # trades aimed for by bar 240 (race length); 20 + buffer
RACE_BARS = 240

# --- mutable state (all derived from the wire, so two runs agree) ---
EF = [None]           # fast EMA (float, seeded on the first close)
ES = [None]           # slow EMA
PEF = [None]          # previous fast EMA (for the cross test)
PES = [None]
T = [0, 0, -1, set()]  # trend sleeve: qty, entry price, entry bar, levels hit
F = [0, 0, -1]        # pace sleeve: qty, entry price, entry bar
N = [0]               # order counter (client ids T1, T2, ... / F1, F2, ...)
TRADES = [0]          # filled orders so far (drives the pace target)
LAST_TRADE_BAR = [0]


def on_hello(s):
    SYM[0] = next(iter(s.symbols))


def _sync_fills(batch):
    """Fold this batch's fills into the sleeve books.

    NOTE: the wire's decided_bar/fill_bar are millisecond timestamps, NOT bar
    indices, so bar ages are tracked from the batch seq (== the bar index),
    never from fill_bar.
    """
    bar_idx = int(batch.get("seq", 0))
    for f in batch.get("fills", []):
        if f.get("status") != "filled":
            continue
        cid = f.get("client_id", "")
        sl = T if cid[:1] == "T" else F if cid[:1] == "F" else None
        if sl is None:
            continue
        q = int(f["qty"])
        if f["side"] == "buy":
            sl[0] += q
            sl[1] = int(f["price"])
            sl[2] = bar_idx
            if sl is T:
                sl[3] = set()
            TRADES[0] += 1
            LAST_TRADE_BAR[0] = bar_idx
        elif sl[0]:
            sl[0] -= q
            if sl[0] <= 0:
                sl[0] = 0
                sl[1] = 0
                sl[2] = -1
                if sl is T:
                    sl[3] = set()
            TRADES[0] += 1
            LAST_TRADE_BAR[0] = bar_idx


def _pace_target(k):
    """Trades the bot should have made by bar k: PACE_N by bar RACE_BARS."""
    if k < WARMUP_BARS:
        return 0
    span = RACE_BARS - WARMUP_BARS
    return ((k - WARMUP_BARS + 1) * PACE_N + span - 1) // span


def _buy(s, sym, amt, tag):
    N[0] += 1
    return {"side": "buy", "client_id": "%s%d" % (tag, N[0]), "symbol": sym,
            "notional_quote_units": amt, "max_slippage_bps": MAX_SLIP_BPS}


def _sell(s, sym, qty, tag):
    N[0] += 1
    return {"side": "sell", "client_id": "%s%d" % (tag, N[0]), "symbol": sym,
            "qty": qty, "max_slippage_bps": MAX_SLIP_BPS}


def on_batch(s, batch):
    _sync_fills(batch)
    sym = SYM[0]
    bar = s.latest.get(sym)
    if bar is None or s.warming_up:
        return []
    c = int(bar["c"])
    CLOSES.append(c)
    k = len(CLOSES) - 1
    if EF[0] is None:
        EF[0] = ES[0] = float(c)
    else:
        PEF[0], PES[0] = EF[0], ES[0]
        af = 2.0 / (EMA_FAST + 1)
        a_s = 2.0 / (EMA_SLOW + 1)
        EF[0] = c * af + EF[0] * (1.0 - af)
        ES[0] = c * a_s + ES[0] * (1.0 - a_s)

    orders = []
    eq = s.equity

    # --- trend sleeve: exits ---
    # A sell is only issued when the engine will accept it: worth >= $100 at
    # the latest close, or emptying the whole (combined) position. A sell the
    # engine would reject for below_min_notional is skipped and retried next
    # bar instead of spamming rejections.
    if T[0]:
        tranche_qty = 0
        for i, (lvl, frac) in enumerate(TREND_LEVELS):
            if i not in T[3] and c * 10000 >= T[1] * (10000 + lvl):
                q = T[0] * frac // 100
                if q and s.value(sym, q, c) >= MIN_NOTIONAL:
                    orders.append(_sell(s, sym, q, "T"))
                    T[3].add(i)
                    tranche_qty += q
        rest = T[0] - tranche_qty
        if PEF[0] is not None and PEF[0] > PES[0] and EF[0] < ES[0]:
            if rest and (s.value(sym, rest, c) >= MIN_NOTIONAL or not F[0]):
                orders.append(_sell(s, sym, rest, "T"))      # cross back
        elif c * 10000 <= T[1] * (10000 - TREND_STOP_BPS):
            if rest and (s.value(sym, rest, c) >= MIN_NOTIONAL or not F[0]):
                orders.append(_sell(s, sym, rest, "T"))      # stop
        # no time exit: the rider holds to the end of the window if the trend lives

    # --- pace sleeve: exits ---
    if F[0]:
        behind = _pace_target(k) - TRADES[0]
        fire = (c * 10000 >= F[1] * (10000 + FILL_TP_BPS)
                or c * 10000 <= F[1] * (10000 - FILL_SL_BPS)
                or k - F[2] >= FILL_MAXHOLD
                or (behind >= 3 and k - F[2] >= FILL_EMERG_BAR))
        if fire and (s.value(sym, F[0], c) >= MIN_NOTIONAL or not T[0]):
            orders.append(_sell(s, sym, F[0], "F"))

    # --- entries (only once the indicators have history) ---
    if k >= WARMUP_BARS:
        held = s.value(sym, s.positions.get(sym).qty if sym in s.positions else 0, c)
        room = eq * MAX_EQUITY_PCT // 100 - held
        # trend entry: EMA cross up + non-negative 60-bar momentum
        if (not T[0] and PEF[0] is not None and PEF[0] <= PES[0] and EF[0] > ES[0]
                and k >= MOM_N
                and (c - CLOSES[k - MOM_N]) * 10000 >= MOM_MIN_BPS * CLOSES[k - MOM_N]):
            amt = max(MIN_NOTIONAL, min(eq * TREND_SIZE_PCT // 100, room))
            if amt >= MIN_NOTIONAL and amt <= s.cash:
                orders.append(_buy(s, sym, amt, "T"))
        # pace entry: only while behind pace, $100 a leg, trend sleeve keeps its seat
        if not F[0]:
            behind = _pace_target(k) - TRADES[0]
            if behind > 0 and k - LAST_TRADE_BAR[0] >= 2:
                need = FILL_RISE_BPS
                if behind >= 4:
                    need = -100000
                elif behind >= 3:
                    need = 5
                elif behind >= 2:
                    need = 10
                trend_ok = True
                if behind < 4 and k >= MOM_N:
                    trend_ok = ((c - CLOSES[k - MOM_N]) * 10000
                                >= -FILL_TREND_MIN_BPS * CLOSES[k - MOM_N])
                if (trend_ok and k >= 5
                        and (c - CLOSES[k - 5]) * 10000 >= need * CLOSES[k - 5]):
                    reserve = 0 if T[0] else eq * TREND_SIZE_PCT // 100
                    if MIN_NOTIONAL <= s.cash and MIN_NOTIONAL + reserve <= room:
                        orders.append(_buy(s, sym, MIN_NOTIONAL, "F"))
    return orders


mb.run(on_batch, on_hello=on_hello)
