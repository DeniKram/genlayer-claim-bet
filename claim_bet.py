# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""
ClaimBet: two-party bets on real-world claims, settled by multi-source AI consensus.

Lifecycle:  OPEN -> ACCEPTED -> SETTLED      (or OPEN -> CANCELLED)

- The creator bets that a claim is TRUE and locks a stake.
- A taker bets FALSE by locking an equal stake.
- Anyone can call resolve(). Each validator renders every source page, asks an
  LLM for a per-source verdict, and aggregates them by majority. Consensus is
  reached on the aggregated verdict only.
- TRUE  -> creator wins the pot.  FALSE -> taker wins the pot.
- UNVERIFIABLE (sources silent or contradicting) -> bet stays ACCEPTED and can be
  resolved again later, e.g. after the event has happened.

Disputes use GenLayer's native appeal process: if resolve() is appealed and the
verdict is overturned, the payout is reverted by the protocol.

Note: GenLayer Studio has no token transfers yet, so stakes use an internal
credit ledger (deposit/withdraw). In production deposit() would be payable.
"""
import json
import typing
from genlayer import *

OPEN = "OPEN"
ACCEPTED = "ACCEPTED"
SETTLED = "SETTLED"
CANCELLED = "CANCELLED"

VERDICTS = ("TRUE", "FALSE", "UNVERIFIABLE")
MAX_SOURCES = 3
MAX_PAGE_CHARS = 8000
MAX_DEPOSIT = 1_000_000


def aggregate(per_source: list) -> str:
    """Majority over definite per-source verdicts; ties or no evidence -> UNVERIFIABLE."""
    t = sum(1 for v in per_source if v == "TRUE")
    f = sum(1 for v in per_source if v == "FALSE")
    if t > f:
        return "TRUE"
    if f > t:
        return "FALSE"
    return "UNVERIFIABLE"


class ClaimBet(gl.Contract):
    balances: TreeMap[str, u256]
    bets: TreeMap[str, str]  # bet id -> JSON-encoded bet record
    next_id: u256

    def __init__(self):
        self.next_id = u256(0)

    # ---------- helpers ----------

    def _sender(self) -> str:
        return gl.message.sender_address.as_hex.lower()

    def _balance(self, who: str) -> int:
        return int(self.balances[who]) if who in self.balances else 0

    def _set_balance(self, who: str, value: int) -> None:
        self.balances[who] = u256(value)

    def _load(self, bet_id: int) -> dict:
        key = str(bet_id)
        if key not in self.bets:
            raise Exception("no such bet")
        return json.loads(self.bets[key])

    def _save(self, bet: dict) -> None:
        self.bets[str(bet["id"])] = json.dumps(bet, sort_keys=True)

    # ---------- credits ----------

    @gl.public.write
    def deposit(self, amount: int) -> int:
        """Test credits (stand-in for a payable deposit)."""
        if amount <= 0 or amount > MAX_DEPOSIT:
            raise Exception("amount must be 1..1000000")
        me = self._sender()
        self._set_balance(me, self._balance(me) + amount)
        return self._balance(me)

    @gl.public.write
    def withdraw(self, amount: int) -> int:
        me = self._sender()
        if amount <= 0 or amount > self._balance(me):
            raise Exception("insufficient balance")
        self._set_balance(me, self._balance(me) - amount)
        return self._balance(me)

    # ---------- bet lifecycle ----------

    @gl.public.write
    def create_bet(self, claim: str, sources: str, stake: int) -> int:
        """sources: up to 3 https URLs separated by commas or spaces."""
        if len(claim) == 0 or len(claim) > 300:
            raise Exception("claim must be 1..300 chars")
        urls = [u for u in sources.replace(",", " ").split() if u]
        if len(urls) == 0 or len(urls) > MAX_SOURCES:
            raise Exception("provide 1..3 source URLs")
        for u in urls:
            if not u.startswith("https://"):
                raise Exception("sources must be https URLs")
        me = self._sender()
        if stake <= 0 or stake > self._balance(me):
            raise Exception("stake must be positive and covered by your balance")

        self._set_balance(me, self._balance(me) - stake)
        bet_id = int(self.next_id)
        self.next_id = u256(bet_id + 1)
        self._save({
            "id": bet_id, "claim": claim, "sources": urls,
            "creator": me, "taker": "", "stake": stake,
            "status": OPEN, "verdict": "", "per_source": [], "reason": "",
        })
        return bet_id

    @gl.public.write
    def accept_bet(self, bet_id: int) -> None:
        bet = self._load(bet_id)
        me = self._sender()
        if bet["status"] != OPEN:
            raise Exception("bet is not open")
        if me == bet["creator"]:
            raise Exception("creator cannot take own bet")
        if self._balance(me) < bet["stake"]:
            raise Exception("insufficient balance to match stake")
        self._set_balance(me, self._balance(me) - bet["stake"])
        bet["taker"] = me
        bet["status"] = ACCEPTED
        self._save(bet)

    @gl.public.write
    def cancel_bet(self, bet_id: int) -> None:
        bet = self._load(bet_id)
        me = self._sender()
        if bet["status"] != OPEN or me != bet["creator"]:
            raise Exception("only the creator can cancel an open bet")
        self._set_balance(me, self._balance(me) + bet["stake"])
        bet["status"] = CANCELLED
        self._save(bet)

    @gl.public.write
    def resolve(self, bet_id: int) -> str:
        bet = self._load(bet_id)
        if bet["status"] != ACCEPTED:
            raise Exception("only accepted bets can be resolved")
        claim = bet["claim"]
        urls = list(bet["sources"])

        def judge_one(url: str) -> dict:
            page = gl.nondet.web.render(url, mode="text")[:MAX_PAGE_CHARS]
            prompt = f"""You are a strict fact-checker settling a bet.
CLAIM: {claim}

SOURCE ({url}) TEXT, may be truncated:
{page}

Using ONLY this source, answer:
- TRUE if it clearly confirms the claim
- FALSE if it clearly contradicts the claim
- UNVERIFIABLE if it does not settle the claim (including if the event has not happened yet)

Return JSON: {{"verdict": "TRUE|FALSE|UNVERIFIABLE", "reason": "<one sentence>"}}"""
            out = gl.nondet.exec_prompt(prompt, response_format="json")
            if isinstance(out, str):
                out = json.loads(out)
            v = str(out.get("verdict", "")).upper()
            if v not in VERDICTS:
                v = "UNVERIFIABLE"
            return {"verdict": v, "reason": str(out.get("reason", ""))[:200]}

        def leader() -> dict:
            results = [judge_one(u) for u in urls]
            per_source = [r["verdict"] for r in results]
            return {
                "verdict": aggregate(per_source),
                "per_source": per_source,
                "reason": " | ".join(r["reason"] for r in results)[:600],
            }

        def validator(leader_result) -> bool:
            # Agree on the aggregated verdict only; per-source votes and
            # wording may differ between validators' LLMs.
            if not isinstance(leader_result, gl.vm.Return):
                return False
            data = leader_result.calldata
            if not isinstance(data, dict) or data.get("verdict") not in VERDICTS:
                return False
            return leader()["verdict"] == data["verdict"]

        result = gl.vm.run_nondet_unsafe(leader, validator)
        verdict = result["verdict"]
        bet["verdict"] = verdict
        bet["per_source"] = result["per_source"]
        bet["reason"] = result["reason"]

        if verdict != "UNVERIFIABLE":
            winner = bet["creator"] if verdict == "TRUE" else bet["taker"]
            pot = 2 * int(bet["stake"])
            self._set_balance(winner, self._balance(winner) + pot)
            bet["status"] = SETTLED
            bet["winner"] = winner
        self._save(bet)
        return verdict

    # ---------- views ----------

    @gl.public.view
    def get_bet(self, bet_id: int) -> dict[str, typing.Any]:
        return self._load(bet_id)

    @gl.public.view
    def get_balance(self, address: str) -> int:
        return self._balance(address.lower())

    @gl.public.view
    def bet_count(self) -> int:
        return int(self.next_id)
