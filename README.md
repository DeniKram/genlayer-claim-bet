# ClaimBet: two-party bets settled by multi-source AI consensus

An Intelligent Contract on GenLayer for peer-to-peer bets on real-world claims.
Two parties lock equal stakes. When the bet is resolved, every validator independently
checks several web sources with an LLM, aggregates the per-source verdicts by majority,
and the network reaches consensus on the final verdict. The winner gets the pot.

## Lifecycle

```
            create_bet            accept_bet             resolve
  (none) ─────────────▶ OPEN ─────────────▶ ACCEPTED ─────────────▶ SETTLED
                         │                     ▲   │
              cancel_bet │                     └───┘ UNVERIFIABLE: stays ACCEPTED,
                         ▼                           can be resolved again later
                     CANCELLED
```

| Verdict | Outcome |
|---|---|
| `TRUE` | Creator wins `2 × stake` |
| `FALSE` | Taker wins `2 × stake` |
| `UNVERIFIABLE` | Nothing paid; bet stays `ACCEPTED` (e.g. the event hasn't happened yet) |

## Consensus design

`resolve()` runs a non-deterministic block with `gl.vm.run_nondet_unsafe(leader, validator)`:

1. **Per source:** `gl.nondet.web.render(url, mode="text")` and then `gl.nondet.exec_prompt(...)` → `TRUE / FALSE / UNVERIFIABLE`.
2. **Aggregate** (deterministic): majority over definite verdicts. A tie or no evidence gives `UNVERIFIABLE`.

   | per-source votes | aggregate |
   |---|---|
   | `[TRUE]` | TRUE |
   | `[TRUE, FALSE]` | UNVERIFIABLE (sources contradict) |
   | `[TRUE, TRUE, FALSE]` | TRUE |
   | `[UNVERIFIABLE, FALSE]` | FALSE |
3. **Validator check:** each validator recomputes the whole pipeline and agrees **only if the aggregated verdict matches**.
   Per-source votes and free-text reasons are not compared, because different LLMs
   may phrase things differently or disagree on one weak source while still agreeing on the outcome.

**Disputes** use GenLayer's native appeal process (Optimistic Democracy) rather than a custom
appeal mechanism: if a `resolve()` transaction is appealed and overturned, the protocol reverts
the payout together with the rest of the state change.

## Methods

| Method | Type | Description |
|---|---|---|
| `deposit(amount)` | write | Add test credits to your balance (1..1,000,000) |
| `withdraw(amount)` | write | Remove credits from your balance |
| `create_bet(claim, sources, stake)` | write | Bet that `claim` is TRUE; `sources` = 1–3 https URLs separated by commas/spaces |
| `accept_bet(bet_id)` | write | Take the FALSE side with an equal stake |
| `cancel_bet(bet_id)` | write | Creator refunds an OPEN bet |
| `resolve(bet_id)` | write | Run the multi-source check and settle |
| `get_bet(bet_id)` | view | Full bet record |
| `get_balance(address)` | view | Credit balance |
| `bet_count()` | view | Number of bets created |

## Example run (GenLayer Studio, full consensus)

Account A: `deposit(1000)`, then `create_bet("Bitcoin whitepaper was published in 2008", "https://en.wikipedia.org/wiki/Bitcoin, https://en.wikipedia.org/wiki/Satoshi_Nakamoto", 100)`
Account B: `deposit(1000)`, then `accept_bet(0)`
Anyone: `resolve(0)`

```json
{
  "id": 0,
  "claim": "Bitcoin whitepaper was published in 2008",
  "creator": "0x79c3bdbeb28cd03ccc05079683036131acc66a3b",
  "taker":   "0x60ce787434bdbd9bdf4567173f565a41e276d9b3",
  "stake": 100,
  "per_source": ["TRUE", "TRUE"],
  "verdict": "TRUE",
  "status": "SETTLED",
  "winner": "0x79c3bdbeb28cd03ccc05079683036131acc66a3b",
  "reason": "The source says bitcoin was invented in 2008 when Satoshi Nakamoto published a white paper ... | The source states that on 31 October 2008, Nakamoto published the white paper ..."
}
```

## Implementation notes

- **Stakes use an internal credit ledger.** GenLayer Studio does not support token transfers yet, so
  `deposit` mints test credits. In production `deposit` would be payable and `withdraw` would transfer GEN.
- **Storage.** Balances live in `TreeMap[str, u256]`. Bets are stored as JSON strings in
  `TreeMap[str, str]`, following the boilerplate's nested-TreeMap workaround.
- **Guards.** The creator can't take their own bet, stakes must be covered by the balance,
  only ACCEPTED bets can be resolved, and only the creator can cancel an OPEN bet.
- **Page text** is truncated to 8,000 characters per source to bound prompt size.

## Run it

1. Open [GenLayer Studio](https://studio.genlayer.com), create `claim_bet.py`, paste the code, and deploy (no constructor args).
2. Follow the example run above, switching accounts in Studio for the taker.

## Related

- [genlayer-fact-checker](https://github.com/DeniKram/genlayer-fact-checker): single-source fact-check oracle (the verdict-only consensus pattern this contract builds on)
