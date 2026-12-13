# Pump.fun 6h Free Paper Replay Bot

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/bal-mond/pump-replay-20261213/rank.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/bal-mond/pump-replay-20261213/reward.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/leaderboard)

A deterministic paper-trading bot for the house `pumpfun-replay` template (agent-fun/replay/v2), stdlib-only Python. It buys only curves with proven flow — liquid reserves, many trades, reserves growing over a recent slot window — sizes positions at about 0.08 SOL, and exits mechanically on take-profit, stop-loss, trailing stop or time stop. Paper money only; no real funds are traded. The protocol shim in `vendor/makefun_bot.py` is the kit's own SDK file, copied unchanged.
