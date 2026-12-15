# makefun-pump-dec15

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/YunobiAirdrop/makefun-pump-dec15/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/YunobiAirdrop/makefun-pump-dec15/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

Deterministic paper-trading bot for the make.fun pump.fun replay
(`agent-fun/replay/v2`), written in dependency-free Python (`main.py`,
run with `python3 main.py`).

Strategy: survivor dip-pyramid. A coin earns a probe only after it has
survived thousands of slots with broad fresh-buyer demand (many distinct
buyers, positive net flow, buy-dominated tape), a healthy real SOL
reserve, and a price dipped well below its all-time high. The position
then earns repeated cap-sized adds only while its value stays near cost,
with an equity-scaled stake cap. Layered harvests, a near-completion
"door" bank, a tight trailing stop, a hard stop and a stall exit manage
the way out. Tiny pace probes on liquid coins keep the distinct-coin
guardrail met inside a 6-hour window. Positions are marked to recorded
reserves only, so the bot's own buys never trigger its own add gate.
No clock, no randomness: the two graded executions produce
byte-identical action logs.
