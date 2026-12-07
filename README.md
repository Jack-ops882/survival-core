# survival-core

The foundation of a trading bot that has to pay for its own life.

It trades any mix of crypto, stocks, ETFs, commodities and FX through any broker you plug in. Every
minute it is charged a **cost of living that rises over time**. That cost comes out of its net worth,
so its **runway** shrinks unless it earns faster than it burns. As the runway shrinks, its **survival
instinct** raises the pressure, and pressure makes it **bet bigger**, inside hard caps. If net worth
reaches the **death line**, it tries to close every position (anything a venue refuses is reported to you)
and never trades again.

**This is a foundation, not a finished trader. Bring your own strategy.** The bot handles the life
(costs, runway, pressure, sizing, stops, death) and the plumbing (brokers, data, books, backtests). The
strategy decides what to trade, and it's meant to be yours. One reference strategy and one template ship
with it. See [Bring your own strategy](#bring-your-own-strategy).

Paper by default. Nothing here moves money between accounts, and live trading needs an explicit
confirmation phrase.

## How a life works

```
cost of living   daily_rate = base_per_day * (1 + rate) ** periods      (or linear; periods = days/weeks/months alive)
net worth        = cash + positions at market - every cost charged so far
runway (days)    = (net worth - death_line) / daily_rate
pressure         = 0 while runway >= comfort_runway_days, rising to 1 as runway reaches 0
risk per trade   = base_risk_pct * (1 + pressure * (max_size_multiplier - 1)), capped at max_risk_pct
position size    = (net worth * risk per trade) / distance to the stop, cut by the position, exposure and cash caps
death            = net worth <= death_line: close everything it can, record the cause, stop forever
```

Phases reported every day: `thriving` (no pressure, above starting capital), `steady`, `pressured`,
`desperate`, `dead`.

## What the example config did on real prices

`config.example.toml` trades 8 instruments: BTC, ETH, SOL, SPY, GLD, NVDA, gold futures and EUR/USD, with
$100 of starting capital, from 2023-12-01 to 2026-12-01 (Coinbase and Yahoo daily data):

| Cost of living | One 3-year life | Many shorter lives (start every 14 days) |
|---|---|---|
| none | alive, $100 -> $172.78, worst drop 10% | 180-day lives: 88% grew, median $106.78 |
| $0.05/day, +5% a month (the example) | died Oct 2026 after peaking at $125.53; paid $133 to live | 1-year lives: 0% died, 19% grew, median $94.93 |
| $0.05/day, +5% a week | died Jan 2025 after peaking at $123.25; paid $120 to live | 180-day lives: 0% died, 14% grew, median $90.06 |

Read it this way: compounding costs eventually outrun a fixed edge. A bot lives forever only if its
returns compound faster than its costs, and pressure makes the end come faster when they don't.

These numbers are optimistic. The instrument list was picked in 2026, and it includes two of the period's
biggest trends (NVDA and gold). Funding, borrow fees and partial fills are not modelled, Yahoo data is
unofficial and delayed, and the past does not repeat on schedule. Run your own backtest before trusting
any setting.

## Bring your own strategy

The included breakout is a reference. In the backtests it came from, it had a modest edge on crypto and
little to none on stocks, futures and FX after costs. Don't run it with real money just because it's
the default: write your own, then let the backtester tell you how often it survives.

A strategy is any class with three things (full contract in `survival/strategy/base.py`):

```python
class MyStrategy:
    def __init__(self, cfg):                 # cfg.params holds your [strategy.params] settings
        self.history_days = 60               # daily bars to fetch per instrument

    def signals(self, bars, instruments, skip, now):
        # bars: {symbol: [Bar, ...]} oldest first; the newest may be unfinished: use completed(bars, now)
        # return [Signal(symbol, direction=1 or -1, strength, stop, reason)], strongest first
        ...

    def exit_due(self, symbol, bars, direction, now):
        # True to close the open position at today's close
        ...
```

Your strategy only decides what to trade and why, and where the protective stop goes. The bot does the
rest: it sizes every trade by the distance to your stop and the current pressure, enforces the caps,
watches the stops, skips symbols already held, charges the cost of living, and handles death. A signal
for an instrument that isn't shortable can't open a short.

Start from the template:

```bash
cp strategies/sma_cross.py strategies/my_strategy.py   # edit the rules
```

```toml
[strategy]
name = "strategies/my_strategy.py:MyStrategy"   # or "my_package.module:MyStrategy" if installed

[strategy.params]
lookback = 30
```

```bash
survival backtest --start 2023-12-01 --end 2026-12-01 --odds --horizon 365
```

Ground rules that keep a backtest honest: decide only on completed bars, don't tune settings on the same
period you judge them on, and include realistic `fee_rate` and `slippage` for every instrument.

## Layout

```
strategies/
  sma_cross.py        template strategy: copy it to start your own
survival/
  strategy/base.py    the strategy contract (Signal, history_days, signals, exit_due) and helpers
  strategy/breakout.py  reference strategy: daily Donchian breakout, long and short, no profit target
  strategy/__init__.py  load_strategy: built-in name, "file.py:Class" or "module:Class"
  life/burn.py        cost of living: the escalating schedule and exact accrual
  life/instinct.py    runway -> pressure -> risk, phases, death
  risk.py             position sizing and caps (per position, gross exposure, cash-only, minimums, shorts)
  ledger.py           the bot's books in SQLite: cash, signed positions, fills, costs, trades, snapshots
  bot.py              the cycle: pay to live, assess, die if needed, stops, once-a-day strategy
  brokers/            paper, manual (alerts for wallets with no API), coinbase, alpaca
  data/               coinbase (crypto), yahoo (stocks, ETFs, futures, FX), retrying HTTP
  backtest.py         replays history through the same Bot; `odds` runs many lives
  app.py              wiring: register new brokers and data providers here
tests/                pytest suite
```

## Quick start (paper)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"            # add ,coinbase for live Coinbase orders
cp config.example.toml config.toml
cp .env.example .env               # optional: Telegram for daily reports
pytest -q

survival backtest --start 2023-12-01 --end 2026-12-01                       # one life
survival backtest --start 2023-12-01 --end 2026-12-01 --odds --horizon 365  # how often does it survive?
survival once                       # one live-data paper cycle
survival run                        # keep living until stopped (or dead)
survival status                     # the books, no network
```

The strategy runs once a day, a few minutes after 00:00 UTC, on completed daily candles. Stops are
checked every cycle.

## Plug in any wallet

A broker is one method:

```python
class MyBroker:
    name = "mywallet"
    def submit(self, order: OrderRequest, quote: Quote) -> OrderResult:
        ...  # send a market order; return filled (qty, avg price, fee), rejected, or pending
```

Register it in `survival/app.py` (`BROKERS["mywallet"] = lambda cfg, notifier: MyBroker(...)`) and set
`broker = "mywallet"` on any instrument. Return `pending` when you can't tell whether an order went
through: the bot then halts new entries until a human checks and runs `survival resume`. Data providers
work the same way (`daily_bars` + `quote`, registered in `PROVIDERS`).

Wallets with no API (funded prop accounts, phone apps) use `broker = "manual"`: the bot sends "PLACE BY
HAND: SELL 2 GC-PERP at market" to Telegram and books the trade as taken.

## Going live

1. Put keys in `.env`: Coinbase CDP key with view + trade and **transfer off**; Alpaca keys (`ALPACA_PAPER=true`
   keeps Alpaca on its paper endpoint even in live mode).
2. Set `mode = "live"` and `SURVIVAL_LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY`. Without both it refuses to start.
3. Start small. The bot keeps its own books and does not reconcile against broker balances yet, so run one
   broker per bot, don't trade the same account by hand, and start a new `db_path` for each new account.

The Coinbase and Alpaca adapters are tested against mocked API responses only. They have not yet placed
an order on a real account, so watch the first live orders by hand.

Safety switches: create the `kill_file` to block entries (stops and exits still run); an unknown order
outcome halts entries; death tries to close every position and reports any it could not close (their
stops stop being watched once the bot stops).

## Not built yet

Reconciliation with broker balances, limit/maker orders, exchange-side stops (stops are watched by the
bot, so they only work while it runs), and funding and borrow costs in backtests.

## License

MIT. See [LICENSE](LICENSE). Use, change and share it freely. It comes with no warranty and is not
financial advice: trading can lose all the money you put in, and the bot's own death line is no
guarantee of anything.
