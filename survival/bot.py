"""One life. Each cycle: pay the cost of living, assess survival, die if it must, work the stops,
and once a day (after the daily candles close) exit and enter on the strategy, sized by the instinct."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from survival.brokers.base import Broker
from survival.config import Config
from survival.data.base import DataRouter
from survival.ledger import Ledger
from survival.life.burn import CostOfLiving
from survival.life.instinct import LifeState, SurvivalInstinct
from survival.notify import Notifier
from survival.risk import size_entry
from survival.strategy import Strategy, load_strategy
from survival.types import Instrument, OrderRequest, Quote

log = logging.getLogger("survival")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Bot:
    def __init__(self, cfg: Config, ledger: Ledger, data: DataRouter, brokers: dict[str, Broker],
                 notifier: Notifier, clock=utcnow, strategy: Strategy | None = None):
        self.cfg = cfg
        self.ledger = ledger
        self.data = data
        self.brokers = brokers
        self.notifier = notifier
        self.clock = clock
        self.living = CostOfLiving(cfg.burn, ledger.born)
        self.instinct = SurvivalInstinct(cfg.instinct, ledger.starting_capital)
        self.strategy = strategy or load_strategy(cfg.strategy)
        self.by_symbol = {i.symbol: i for i in cfg.instruments}

    # ---- helpers ------------------------------------------------------------------------------
    def broker_for(self, inst: Instrument) -> Broker:
        name = inst.broker if self.cfg.live else "paper"
        if name not in self.brokers:
            raise KeyError(f"{inst.symbol}: no broker named {name!r} is set up")
        return self.brokers[name]

    def _quotes(self, symbols, now: datetime) -> dict[str, Quote]:
        found = {}
        for s in symbols:
            try:
                found[s] = self.data.quote(self.by_symbol[s], now)
            except Exception as exc:
                log.warning("quote %s failed: %s", s, exc)
        return found

    def state(self, prices: dict[str, float], now: datetime) -> LifeState:
        return self.instinct.assess(self.ledger.net_worth(prices), self.living.daily_rate(now), self.ledger.dead)

    def halted(self) -> str:
        return self.ledger.get("halt") or ""

    def _trade(self, inst: Instrument, side: str, qty: float, quote: Quote, reason: str, now: datetime,
               stop: float | None = None) -> float | None:
        order = OrderRequest(inst, side, qty, reason, f"sv-{uuid.uuid4().hex[:20]}")
        result = self.broker_for(inst).submit(order, quote)
        if result.status == "pending":
            self.ledger.set("halt", f"{inst.symbol} {side} outcome unknown: {result.message}")
            self.notifier.send(f"HALTED: {inst.symbol} {side} {qty:.6g} outcome unknown ({result.message}). "
                               "No new entries until a human checks the account and clears 'halt'.")
            return None
        if result.status != "filled" or result.filled_qty <= 0:
            self.notifier.send(f"Order rejected: {inst.symbol} {side} {qty:.6g} ({result.message})")
            return None
        return self.ledger.apply_fill(inst.symbol, side, result.filled_qty, result.avg_price, result.fee, reason,
                                      self.broker_for(inst).name, now, result.broker_order_id, order.client_id, stop)

    def close(self, symbol: str, quote: Quote, reason: str, now: datetime) -> float | None:
        pos = self.ledger.positions().get(symbol)
        if pos is None:
            return None
        side = "sell" if pos.qty > 0 else "buy"
        return self._trade(self.by_symbol[symbol], side, abs(pos.qty), quote, reason, now)

    # ---- the cycle ----------------------------------------------------------------------------
    def cycle(self) -> LifeState:
        now = self.clock()
        if self.ledger.dead:
            return self.state({}, now)
        self.ledger.accrue_burn(self.living, now)
        positions = self.ledger.positions()
        quotes = self._quotes(positions, now)
        prices = {s: q.mid for s, q in quotes.items()}
        life = self.state(prices, now)
        if life.dead:
            self.die(now, quotes, prices, life)
            return self.state(prices, now)
        stopped = self.check_stops(now, quotes)
        if self._daily_due(now):
            self.ledger.set("last_eval_day", now.strftime("%Y-%m-%d"))
            self.daily(now, skip_extra=stopped)
        positions = self.ledger.positions()
        quotes.update(self._quotes([s for s in positions if s not in quotes], now))
        prices = {s: q.mid for s, q in quotes.items()}
        life = self.state(prices, now)
        self.ledger.snapshot(now, prices, life.pressure, life.phase)
        return life

    def _daily_due(self, now: datetime) -> bool:
        minutes = now.hour * 60 + now.minute
        return self.ledger.get("last_eval_day") != now.strftime("%Y-%m-%d") and minutes >= self.cfg.eval_minute

    def check_stops(self, now: datetime, quotes: dict[str, Quote]) -> set[str]:
        """Close every position whose protective stop was touched; return the symbols that were closed."""
        stopped: set[str] = set()
        for symbol, pos in self.ledger.positions().items():
            if pos.stop is None or symbol not in quotes:
                continue
            q = quotes[symbol]
            rng = self.data.day_range(self.by_symbol[symbol], now)
            if rng is not None:  # backtest: the bar since the last cycle
                open_, high, low = rng
                hit = low <= pos.stop if pos.qty > 0 else high >= pos.stop
                fill = min(open_, pos.stop) if pos.qty > 0 else max(open_, pos.stop)
            else:
                hit = q.bid <= pos.stop if pos.qty > 0 else q.ask >= pos.stop
                fill = q.bid if pos.qty > 0 else q.ask
            if hit:
                pnl = self.close(symbol, Quote(symbol, fill, fill, now), "stop", now)
                if pnl is not None:
                    stopped.add(symbol)
                    self.notifier.send(f"STOP {symbol} at {fill:.6g}. P&L {pnl:+.2f}.")
        return stopped

    def daily(self, now: datetime, skip_extra: set[str] | None = None) -> None:
        bars = {}
        for inst in self.cfg.instruments:
            try:
                bars[inst.symbol] = self.data.bars(inst, now, self.strategy.history_days)
            except Exception as exc:
                log.warning("bars %s failed: %s", inst.symbol, exc)
        lines = []
        exited = set()
        for symbol, pos in self.ledger.positions().items():
            if symbol in bars and self.strategy.exit_due(symbol, bars[symbol], pos.direction, now):
                q = self._quotes([symbol], now).get(symbol)
                pnl = self.close(symbol, q, "exit rule", now) if q else None
                if pnl is not None:
                    exited.add(symbol)
                    lines.append(f"CLOSED {symbol} ({'long' if pos.qty > 0 else 'short'}) P&L {pnl:+.2f}")
        held = set(self.ledger.positions())
        # A symbol stopped out earlier in this same cycle must not be re-entered at today's close.
        skip = held | exited | (skip_extra or set())
        if self.cfg.kill_file.exists():
            skip = set(self.by_symbol)
            lines.append("Kill file present: no new entries.")
        elif self.halted():
            skip = set(self.by_symbol)
            lines.append(f"Halted: {self.halted()}")
        for sig in self.strategy.signals(bars, self.cfg.instruments, skip, now):
            if self.halted():
                # An earlier order in this same loop had an unknown outcome: do not add new risk on top.
                lines.append(f"Halted: {self.halted()} (no further entries this cycle)")
                break
            if sig.symbol not in self.by_symbol or sig.direction not in (1, -1):
                log.warning("strategy returned an unusable signal: %s", sig)
                continue
            if sig.symbol in skip or sig.symbol in self.ledger.positions():
                continue  # enforced here too, so a strategy that ignores `skip` can't double up
            inst = self.by_symbol[sig.symbol]
            q = self._quotes([sig.symbol], now).get(sig.symbol)
            if q is None:
                continue
            positions = self.ledger.positions()
            all_quotes = self._quotes(positions, now)
            prices = {s: x.mid for s, x in all_quotes.items()}
            life = self.state(prices, now)
            price = q.ask if sig.direction > 0 else q.bid
            sizing = size_entry(inst, sig.direction, price, sig.stop, life, self.cfg.instinct, self.ledger.cash,
                                self.ledger.gross_exposure(prices), len(positions))
            if not sizing.ok:
                log.debug("skip %s: %s", sig.symbol, sizing.reason)
                continue
            side = "buy" if sig.direction > 0 else "sell"
            if self._trade(inst, side, sizing.qty, q, sig.reason, now, stop=sig.stop) is not None:
                lines.append(f"OPENED {'LONG' if sig.direction > 0 else 'SHORT'} {sig.symbol} {sizing.qty:.6g} "
                             f"(${sizing.notional:.2f}, risking ${sizing.risk:.2f}, stop {sig.stop:.6g}) - {sig.reason}")
        quotes = self._quotes(self.ledger.positions(), now)
        life = self.state({s: x.mid for s, x in quotes.items()}, now)
        body = "\n".join(lines) if lines else "No trades today."
        self.notifier.send(f"Daily {now:%Y-%m-%d}\n{body}\n{life.summary()}")

    def die(self, now: datetime, quotes: dict[str, Quote], prices: dict[str, float], life: LifeState) -> None:
        for symbol in list(self.ledger.positions()):
            q = quotes.get(symbol)
            if q is not None:
                self.close(symbol, q, "death", now)
        leftover = self.ledger.positions()
        if leftover:
            # Death is permanent, so these can only be closed by hand: say exactly what is open and that it is unwatched.
            # Keep a more specific halt (e.g. "outcome unknown") if one already explains why the close failed.
            if not self.halted():
                self.ledger.set("halt", f"death could not close {', '.join(leftover)}")
            detail = ", ".join(
                f"{symbol} {pos.qty:+.6g} (stop {pos.stop if pos.stop is not None else 'none'})"
                for symbol, pos in leftover.items()
            )
            self.notifier.send(
                f"DEATH LEFT OPEN POSITIONS: {detail}. The bot has stopped, so their protective stops are no "
                "longer watched. Close them by hand; the ledger is dead."
            )
        cause = f"net worth {life.net_worth:.2f} hit the death line {self.cfg.instinct.death_line:.2f}"
        self.ledger.mark_dead(now, cause)
        trades = self.ledger.trades()
        wins = sum(1 for t in trades if t["pnl"] > 0)
        self.notifier.send(
            f"DEAD. {cause}. Lived {(now - self.ledger.born).days} days, {len(trades)} trades ({wins} wins), "
            f"paid {self.ledger.costs_total():.2f} to stay alive. Start a new ledger to live again."
        )
