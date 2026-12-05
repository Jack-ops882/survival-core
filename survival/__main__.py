"""survival run | once | status | resume | backtest   (all take --config, default config.toml)"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
from datetime import datetime, timezone

from survival import config as config_mod


def _cfg(args):
    return config_mod.load(args.config)


def cmd_run(args) -> int:
    from survival.app import build_bot

    bot = build_bot(_cfg(args))
    stopping = []
    signal.signal(signal.SIGINT, lambda *_: stopping.append(1))
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
    failures = 0
    while not stopping:
        try:
            life = bot.cycle()
            failures = 0
            logging.info("%s", life.summary())
            if life.dead:
                logging.warning("the bot is dead; stopping")
                return 0
            wait = bot.cfg.cycle_seconds
        except Exception:
            failures += 1
            logging.exception("cycle failed")
            wait = min(300, 2 ** failures)
        end = time.monotonic() + wait
        while not stopping and time.monotonic() < end:
            time.sleep(0.5)
    return 0


def cmd_once(args) -> int:
    from survival.app import build_bot

    print(build_bot(_cfg(args)).cycle().summary())
    return 0


def cmd_status(args) -> int:
    from survival.ledger import Ledger

    cfg = _cfg(args)
    ledger = Ledger(cfg.db_path, cfg.starting_capital)
    last = ledger.conn.execute("SELECT * FROM snapshots ORDER BY rowid DESC LIMIT 1").fetchone()
    print(f"mode {cfg.mode} | born {ledger.born:%Y-%m-%d} | {'DEAD: ' + ledger.get('cause_of_death') if ledger.dead else 'alive'}")
    if last:
        print(f"last cycle {last['ts']}: net worth {last['net_worth']:.2f}, equity {last['equity']:.2f}, "
              f"cash {last['cash']:.2f}, cost of living paid {last['costs']:.2f}, {last['phase']} ({last['pressure']:.0%} pressure)")
    for s, p in ledger.positions().items():
        print(f"  {'LONG ' if p.qty > 0 else 'SHORT'} {s} {abs(p.qty):.6g} @ {p.avg_price:.6g} stop {p.stop}")
    if ledger.get("halt"):
        print(f"HALTED: {ledger.get('halt')}  (check the account, then: survival resume)")
    return 0


def cmd_resume(args) -> int:
    from survival.ledger import Ledger

    cfg = _cfg(args)
    ledger = Ledger(cfg.db_path, cfg.starting_capital)
    ledger.set("halt", "")
    print("halt cleared")
    return 0


def cmd_backtest(args) -> int:
    from survival import backtest

    cfg = _cfg(args)
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc)
    history = backtest.fetch_history(cfg, start, end)
    if args.odds:
        _results, text = backtest.odds(cfg, history, start, end, args.horizon, args.every)
        print(text)
    else:
        print(backtest.run(cfg, history, start, end).summary())
    return 0


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(prog="survival")
    parser.add_argument("--config", default="config.toml")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="live or paper loop until stopped or dead")
    sub.add_parser("once", help="one cycle, print the bot's state")
    sub.add_parser("status", help="print the books without touching the network")
    sub.add_parser("resume", help="clear a halt after checking the account by hand")
    bt = sub.add_parser("backtest", help="replay history through the same bot")
    bt.add_argument("--start", required=True)
    bt.add_argument("--end", required=True)
    bt.add_argument("--odds", action="store_true", help="many start dates: how often does it survive?")
    bt.add_argument("--horizon", type=int, default=180)
    bt.add_argument("--every", type=int, default=14)
    args = parser.parse_args(argv)
    return {"run": cmd_run, "once": cmd_once, "status": cmd_status, "resume": cmd_resume,
            "backtest": cmd_backtest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
