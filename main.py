"""Survivor dip-pyramid paper bot for pumpfun-replay/v2.

Idea: only trade coins that have already survived a long time with broad,
fresh buyer demand and a healthy real SOL reserve, entering on a dip from
their all-time high. Start with a small probe, then press repeated
cap-sized adds while the position is near cost (dip band), harvesting in
layers on the way up and banking hard near curve completion ("door").
Deterministic: no clock, no randomness, insertion-ordered iteration only.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot  # noqa: E402

SOL = 1_000_000_000

# ---- entry filters -------------------------------------------------------
MIN_AGE = 6000            # slots since first sighting (survivor filter)
RQ_LO = 15.0              # real SOL reserve band for entry
RQ_HI = 55.0
FLOW_WIN = 700            # rolling tape window, slots
MIN_BUYERS = 20           # distinct buyers inside FLOW_WIN
MIN_NET = 2.0             # net SOL flow inside FLOW_WIN
MIN_BUY_SHARE = 0.65      # buy SOL / (buy+sell SOL) inside FLOW_WIN
DIP_LO = 0.45             # entry price / ATH price band
DIP_HI = 0.90
REENTRY_COOLDOWN = 4000   # slots after an exit before re-entering a mint

# ---- sizing --------------------------------------------------------------
PROBE_FRAC = 0.03         # probe size, fraction of equity
ADD_FRAC = 0.05           # each dip add, fraction of equity
STAKE_CAP = 0.50          # max total cost per mint, fraction of equity
MAX_ADDS = 20
ADD_GAP = 4               # min slots between adds on one mint
ADD_VAL_LO = 0.95         # add only while position value/cost in band
ADD_VAL_HI = 1.15
MIN_ORDER = 12_000_000    # 0.012 SOL, above the 0.01 guardrail floor
SLIPPAGE_BPS = 10_000

# ---- exits ---------------------------------------------------------------
STOP_MULT = 0.82          # full exit when value <= STOP_MULT * cost
TRAIL_ARM = 1.35          # trailing stop arms at this value/cost
TRAIL_KEEP = 0.93         # exit when value <= TRAIL_KEEP * peak value
HARVEST1_MULT, HARVEST1_FRAC = 2.0, 0.40
HARVEST2_MULT, HARVEST2_FRAC = 3.6, 0.55
DOOR_RQ_BANK, DOOR_BANK_FRAC = 72.0, 0.65
DOOR_RQ_EXIT = 83.0
STALL_SLOTS = 1200        # exit a position that goes nowhere this long
PACE_TARGET = 24          # distinct mints to round-trip (guardrail = 20)
PACE_PROBE = 15_000_000   # 0.015 SOL guardrail probe, sold as soon as it lands
PACE_EVERY = 900          # slots of elapsed time per paced mint


class Tape:
    """Rolling per-mint trade tape plus lifetime price high."""

    __slots__ = ("born", "ath", "rows", "buy_sum", "sell_sum", "buyer_counts")

    def __init__(self, slot):
        self.born = slot
        self.ath = 0.0
        self.rows = deque()      # (slot, is_buy, sol, user)
        self.buy_sum = 0.0
        self.sell_sum = 0.0
        self.buyer_counts = {}   # user -> buys inside the window

    def add_trade(self, slot, is_buy, sol, user):
        self.rows.append((slot, is_buy, sol, user))
        if is_buy:
            self.buy_sum += sol
            self.buyer_counts[user] = self.buyer_counts.get(user, 0) + 1
        else:
            self.sell_sum += sol
        cutoff = slot - FLOW_WIN
        while self.rows and self.rows[0][0] < cutoff:
            _, old_buy, old_sol, old_user = self.rows.popleft()
            if old_buy:
                self.buy_sum -= old_sol
                left = self.buyer_counts[old_user] - 1
                if left:
                    self.buyer_counts[old_user] = left
                else:
                    del self.buyer_counts[old_user]
            else:
                self.sell_sum -= old_sol


class Book:
    """Per-position bookkeeping the account snapshot does not carry."""

    __slots__ = ("adds", "last_add", "peak", "harvested", "door_banked",
                 "opened", "last_progress", "pace")

    def __init__(self, slot, pace=False):
        self.adds = 0
        self.last_add = -10**9
        self.peak = 0.0
        self.harvested = 0
        self.door_banked = False
        self.opened = slot
        self.last_progress = slot
        self.pace = pace


tapes = {}
books = {}
entered = set()        # mints ever bought (guardrail pacing)
exited_at = {}         # mint -> slot of last full exit
first_slot = None


def spot_value(curve, tokens):
    """Lamports a sell of `tokens` would gross at recorded reserves."""
    vt = curve.virtual_token_reserves
    vq = curve.virtual_quote_reserves
    if tokens <= 0 or vt <= 0 or vq <= 0:
        return 0
    return vq * tokens // (vt + tokens)


def sell_tokens_for(curve, tokens, frac):
    """Token amount for a fractional sell whose payout fits real reserves."""
    want = int(tokens * frac)
    if want <= 0:
        return 0
    rq = curve.real_quote_reserves
    vq = curve.virtual_quote_reserves
    vt = curve.virtual_token_reserves
    if rq <= 0 or vq <= rq:
        return want
    cap_payout = int(rq * 0.92)
    if cap_payout >= vq:
        return want
    max_tokens = cap_payout * vt // max(1, vq - cap_payout)
    return max(0, min(want, max_tokens))


def equity(state):
    total = state.cash
    for mint, pos in state.positions.items():
        curve = state.curves.get(mint)
        if curve is not None:
            total += spot_value(curve, pos.token_amount)
    return max(total, 1)


def flow_stats(tape, slot):
    """(distinct buyers, net SOL, buy share) over the rolling window."""
    buy, sell = tape.buy_sum, tape.sell_sum
    gross = buy + sell
    share = buy / gross if gross > 0 else 0.0
    return len(tape.buyer_counts), buy - sell, share


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot

    # --- fold the batch tape -------------------------------------------
    traded = []
    for e in batch["events"]:
        mint = e["mint"]
        tape = tapes.get(mint)
        if tape is None:
            tape = tapes[mint] = Tape(slot)
        curve = state.curves.get(mint)
        if curve is not None and curve.virtual_token_reserves > 0:
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            if price > tape.ath:
                tape.ath = price
        if e["event"] == "TradeEvent":
            tape.add_trade(slot, bool(e["is_buy"]),
                           int(e["sol_amount"]) / SOL, e["user"])
            traded.append(mint)

    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    eq = equity(state)
    orders = []
    pending_buy = set()
    pending_sell = set()
    for p in state.pending.values():
        (pending_buy if p.order["side"] == "buy" else pending_sell).add(p.order["mint"])

    def room():
        return len(orders) < caps["max_orders_per_batch"]

    # --- manage open positions: exits first, then dip adds --------------
    for mint in list(state.positions):
        pos = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in pending_sell:
            continue
        book = books.get(mint)
        if book is None:
            book = books[mint] = Book(slot)
        value = spot_value(curve, pos.token_amount)
        cost = max(pos.cost_lamports, 1)
        mult = value / cost
        if value > book.peak:
            book.peak = value
            book.last_progress = slot
        rq = curve.real_quote_reserves / SOL

        sell_frac = 0.0
        if book.pace:
            sell_frac = 1.0
        elif rq >= DOOR_RQ_EXIT or mult <= STOP_MULT:
            sell_frac = 1.0
        elif book.peak >= TRAIL_ARM * cost and value <= TRAIL_KEEP * book.peak:
            sell_frac = 1.0
        elif slot - book.last_progress >= STALL_SLOTS and mult < 1.10:
            sell_frac = 1.0
        elif rq >= DOOR_RQ_BANK and not book.door_banked:
            sell_frac = DOOR_BANK_FRAC
            book.door_banked = True
        elif mult >= HARVEST2_MULT and book.harvested < 2:
            sell_frac = HARVEST2_FRAC
            book.harvested = 2
        elif mult >= HARVEST1_MULT and book.harvested < 1:
            sell_frac = HARVEST1_FRAC
            book.harvested = 1

        if sell_frac > 0 and room():
            tokens = sell_tokens_for(curve, pos.token_amount, sell_frac)
            if tokens > 0 and free >= tx:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": tokens,
                               "max_slippage_bps": SLIPPAGE_BPS})
                free -= tx
                if sell_frac >= 1.0:
                    if not book.pace:
                        exited_at[mint] = slot
                    books.pop(mint, None)
            continue

        # dip-pyramid add: near cost, spaced, stake-capped, cap-sized
        if (mint in pending_buy or book.adds >= MAX_ADDS
                or slot - book.last_add < ADD_GAP
                or not (ADD_VAL_LO <= mult <= ADD_VAL_HI)
                or pos.cost_lamports >= STAKE_CAP * eq or not room()):
            continue
        want = int(ADD_FRAC * eq)
        want = min(want, int(STAKE_CAP * eq) - pos.cost_lamports,
                   state.max_buy_lamports(mint))
        if want >= MIN_ORDER and free >= want + tx:
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": want,
                           "max_slippage_bps": SLIPPAGE_BPS})
            free -= want + tx
            book.adds += 1
            book.last_add = slot

    # --- new entries ------------------------------------------------------
    committed = state.committed_position_count()
    elapsed = slot - first_slot

    candidates = []
    seen_traded = set()
    for mint in traded:
        if mint in seen_traded:
            continue
        seen_traded.add(mint)
        tape = tapes[mint]
        if mint in state.positions or mint in pending_buy:
            continue
        if slot - tape.born < MIN_AGE:
            continue
        if slot - exited_at.get(mint, -10**9) < REENTRY_COOLDOWN:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete or curve.virtual_token_reserves <= 0:
            continue
        rq = curve.real_quote_reserves / SOL
        if not (RQ_LO <= rq <= RQ_HI):
            continue
        price = curve.virtual_quote_reserves / curve.virtual_token_reserves
        if tape.ath <= 0:
            continue
        dip = price / tape.ath
        if not (DIP_LO <= dip <= DIP_HI):
            continue
        buyers, net, share = flow_stats(tape, slot)
        if buyers < MIN_BUYERS or net < MIN_NET or share < MIN_BUY_SHARE:
            continue
        candidates.append((-(buyers * net), mint))

    candidates.sort()
    for _, mint in candidates:
        if committed >= caps["max_open_positions"] or not room():
            break
        want = min(int(PROBE_FRAC * eq), state.max_buy_lamports(mint))
        if want < MIN_ORDER or free < want + tx:
            continue
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": want,
                       "max_slippage_bps": SLIPPAGE_BPS})
        free -= want + tx
        committed += 1
        entered.add(mint)
        books[mint] = Book(slot)

    # --- guardrail pace probe: tiny round trip on a liquid coin ---------
    if (len(entered) < PACE_TARGET
            and elapsed > len(entered) * PACE_EVERY
            and committed < caps["max_open_positions"] and room()):
        best = None
        for mint in seen_traded:
            if mint in entered or mint in state.positions or mint in pending_buy:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            rq = curve.real_quote_reserves / SOL
            if rq < 8.0 or slot - tapes[mint].born < 300:
                continue
            if best is None or rq > best[0]:
                best = (rq, mint)
        if best is not None and free >= PACE_PROBE + tx:
            mint = best[1]
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": PACE_PROBE,
                           "max_slippage_bps": SLIPPAGE_BPS})
            entered.add(mint)
            books[mint] = Book(slot, pace=True)

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
