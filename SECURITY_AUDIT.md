# Protocol Security Audit — CDAO / Pro Token

**Scope:** `contracts/` — the three verified BSC contracts in this repository.

| Contract | Address | Role |
|---|---|---|
| `Token` ("Pro", `src/ProToken.sol`) | `0x8D65744527f55d0b2338350912d5C99A81ddF0e2` | Reserve asset, mintable, 2.5% sell tax |
| `CDaoToken` (`src/CToken.sol`) | `0xa9d33E9203E7d4B9EA8f37Eca73CFe810C5d7cD0` | Fixed 180M supply, 28% sell tax |
| `PancakePair` | `0x86aC451a0c0bcAc5b74116Ae90832e89E9c630df` | AMM venue (CDAO/PRO) |

**Verification performed.** ABIs were diffed against the sources (exact match — the sources are the deployed code). Both vendored OpenZeppelin trees are byte-identical to each other and match upstream v5.5.0 `ERC20` / v5.0.0 `Ownable`. `PancakePair`, `PancakeERC20`, `SafeMath`, `UQ112x112`, `Math` are canonical PancakeSwap V2 — the two pairs' runtime bytecode hashes are identical (`60e4bcb1…62f8`) and both originate from the canonical factory `0xcA143Ce3…50c73`. **No tampering in any vendored dependency.** All live state below was read from BSC mainnet at block ~115,804,074 and transfer-restriction behaviour was confirmed empirically with `eth_call` probes.

---

## Verdict

**Zero findings clear the disproportionality + reachability + scope gate.**

The custom surface is small and, for an unprivileged actor, arithmetically sound: the tax logic conserves value exactly, and every deviation it introduces is *conservative for the pool* (the AMM is credited less than the sender is debited, never more). No sequence of flash loans, atomic multi-step calls, Sybil addresses, boundary inputs, or hostile-token behaviour lets an actor take out more than they put in.

This is not a clean bill of health. The protocol's dominant risks are **real, protocol-scale, and currently live** — but they are all exercisable only by privileged keys, which the brief explicitly excludes. They are documented in §6 rather than suppressed.

---

## 1. System model

**What backs what.** There is no vault, no share accounting, and no debt. Value is held in two PancakeSwap V2 pairs and the accounting identity is the AMM's own: `reserve == balanceOf(pair)` after every pair operation, with `k` non-decreasing net of fees.

- **PRO/USDT** (`0x63844bd4…`) — 44,464,271 USDT / 738,947 PRO → **PRO ≈ $60.17**, FDV ≈ $635M. This pool is the protocol's real collateral: **$44.46M**.
- **CDAO/PRO** (`0x86aC451a…`) — 90,257 PRO (**$5.43M**) / 1,649,213 CDAO → CDAO ≈ $3.29. CDAO is priced *in* PRO, so PRO is the reserve asset for both.

**Value entry/exit paths.** (1) AMM swaps; (2) LP mint/burn; (3) the sell tax — PRO diverts 2.5% to `feeReceiver`, CDAO burns 28% to `DEAD`; (4) `balancePool()`, which burns a slice of the pair's own token balance and `sync()`s, permanently repricing the pair; (5) `Token.mint()` — **uncapped**, callable only by `treasury`.

**Authority model.** Two disjoint roles per token plus a mint role.

| Power | PRO | CDAO |
|---|---|---|
| `owner` | **`0xdEaD` — renounced** | `0xb9a393ee…` (EOA) |
| `governance` | `0x96079ef9…` (proxy) | `0xc2D8595F…` (proxy, hardcoded in constructor) |
| `treasury` (uncapped mint) | `0xf9074b5c…` (proxy) | — (fixed supply) |
| `setSellRates` | governance, capped ≤3000 | **owner, uncapped** |
| `setTargetRatio` | owner (≤500) | governance (≤500) |

PRO's ownership renunciation **permanently freezes** `addWhitelist`, `removeWhitelist`, `setTargetPool`, `setTreasury`, `setTargetRatio` and `setTransferState`. Live consequences: `transferStatus` is pinned `true` (protective — PRO can never be frozen), `targetRatio` is pinned at the **5% maximum**, the whitelist is pinned at `{feeReceiver 0x543302e9, CDAO-governance 0xc2D8595F}`, and `treasury` is pinned forever.

All four privileged addresses are ERC-1967 proxies (admin-gated `upgradeToAndCall`, delegatecall fallback), each upgradeable by a distinct EOA. Their implementations are **not in this repository** — see §7.

## 2. Invariants

1. **Supply conservation** — for every `_update`, debits from `_from` equal credits to `_to` plus fee recipients; `totalSupply` moves only via `mint`.
2. **Mint authority** — only `treasury` increases PRO supply; CDAO supply is immutable at 180M.
3. **Tax completeness** — every non-whitelisted transfer into `targetPool` pays `sellRatio`; the exemption set is exactly `whitelist`.
4. **No fee-induced credit inflation** — the pair is never credited more than it physically received.
5. **AMM solvency** — `reserve ≤ balanceOf(pair)` after every operation; no actor withdraws more than pro-rata.
6. **Burn-rate bound** — `balancePool()` removes at most `targetRatio` (≤5%) of the pair's balance, at most once per cooldown, and reads the balance *before* burning.
7. **Role integrity** — `owner`/`governance`/`treasury` are assignable only by their designated controllers; no initialization gap.
8. **Restriction symmetry** — the `transferStatus` gate cannot be escaped by any non-whitelisted address (except transfers to `DEAD`).
9. **Allowance integrity** — `transferFrom` spends allowance for the full pre-tax amount.
10. **No reentrancy** — neither token yields control mid-`_update`.

**Result: all ten hold against an unprivileged attacker.** Invariants 3, 6 and 8 are *bypassable by privileged roles by design* (§6).

## 3. Why the tax logic is sound

The core of both tokens is the `_update` override. Enumerating the branch condition exhaustively over `(_from==pool, _to==pool, whitelist[_from], whitelist[_to], transferStatus, _to==DEAD)`:

```solidity
if ((_from == targetPool && !whitelist[_to]) || (_to == targetPool && !whitelist[_from])) {
    if (_from == targetPool) { ...transferStatus gate... }
    else if (_to == targetPool) {
        uint256 sellfeeAmount = _amount * sellRatio / BASE_100;
        if (sellfeeAmount > 0) {
            if (sellfeeAmount >= _amount) revert InvalidRatio();
            super._update(_from, feeReceiver, sellfeeAmount);   // _from -= fee
            _amount -= sellfeeAmount;
        }
    }
}
super._update(_from, _to, _amount);                            // _from -= (amount - fee)
```

The sell branch is reachable **iff** `_to == targetPool && !whitelist[_from]` — `whitelist` is the sole exemption, and on PRO it is frozen. Sender is debited exactly `_amount`; pool credited `_amount - fee`; `feeReceiver` credited `fee`. Conservation holds (invariant 1), and the pair receives *less* than the sender sent, which makes PancakeSwap's balance-delta accounting strictly conservative — the K check in `swap()` is computed from real balances, so the tax raises the attacker's cost and can never manufacture phantom input (invariant 4). Minting directly to the pool splits into two `super._update` calls totalling exactly `_amount`; no inflation.

`balancePool()` reads `balanceOf(targetPool)` *before* burning, routes through the `_from == targetPool` branch (so the burn is never itself taxed), and `sync()`s afterwards — leaving `reserve == balance` with no skimmable residue. Measured live at a pinned block: **drift = 0 on both tokens in both pairs.**

## 4. Empirical confirmation of the restriction gate

`eth_call` probes against live state, with `from` spoofed to the pair:

| Probe | Result |
|---|---|
| CDAO pair → attacker (buy leg) | `REVERT Disabled()` |
| CDAO pair → `DEAD` | `SUCCESS` (documented exemption) |
| CDAO pair → whitelisted governance | `SUCCESS` |
| PRO pair → attacker (buy leg) | `SUCCESS` (`transferStatus == true`) |

This matches the code exactly and confirms CDAO is currently in a **buy-disabled** state.

## 5. Coverage — candidates considered and dismissed

| Candidate | Reason dismissed |
|---|---|
| Sell-tax evasion via a second, non-`targetPool` pair | No gain — any arbitrageur closing the loop must sell into the taxed pool; the WBNB/PRO liquidity only exists at `targetPool`. Attacker funds both sides. |
| Dust-splitting to zero the tax (`amount*250/10000 == 0` for `amount ≤ 39`) | Uneconomic by ~9 orders of magnitude: **426,125,444 transfers to move $1,000**. Small-edge-case exclusion. |
| Flash-swap borrow PRO / repay in PRO | Repayment is taxed 2.5%; attacker must supply **more**, never less. |
| Flash-swap borrow USDT / repay in PRO | Same — K check reads real balances; tax raises cost. |
| Reentrancy via `balancePool` → `sync()` (state write after external call) | `lastBalanceTime` is written after the call, but reentry requires `msg.sender == governance`; a callback from `targetPool` fails `onlyGovernance`. `sync()` is `lock`ed and callback-free. Unreachable. |
| `skim()` free-value faucet | Requires `balance > reserve`. `balancePool` syncs; the tax reduces (never inflates) pool balance. Measured drift = 0 at a pinned block. Intra-tx variants are mempool-ordering → out of scope. |
| Stale `reserve > balance` corrupting the K check | Direction is conservative — an over-stated reserve makes K *harder*, protecting the pool. |
| `kLast` not updated by `balancePool` | Only suppresses PancakeSwap's own LP fee mint until `k` recovers. No attacker gain. |
| Fee-on-transfer loss when adding liquidity (28% of the CDAO leg donated to incumbent LPs) | Self-inflicted by the depositor; capturing it requires *other users to deposit mid-exploit* → explicitly out of scope. |
| Orphaned-LP theft via `pair.burn(attacker)` | Requires a victim to strand LP tokens in the pair; the router's path is atomic and reverts wholesale under CDAO's gate, so no orphan is created. Mempool-ordering → out of scope. |
| `to == pair` self-swap | Standard V2 behaviour: `amount0In == amount0Out` forces the K check to require `amount0Out == 0`. Reverts. |
| `swap`/`burn` routed to `DEAD` to exploit the `_to != DEAD` exemption | Output is destroyed, input still required. Pure loss. With `data`, `pancakeCall` on codeless `DEAD` reverts on the 0.5.16 `extcodesize` check. |
| Donating PRO before `balancePool` to inflate `burnAmount` | Burns the attacker's own donation. Negative EV. |
| `balancePool` DoS via `burnAmount == 0` | Needs the pool balance below 20 base units — requires buying out the entire pool. |
| `sellfeeAmount >= _amount` revert as a griefing lever | Unreachable on PRO (`sellRatio` capped at 3000; fee `== 0` for `amount ≤ 3`). On CDAO it is owner-reachable → §6.3. |
| Front-running / sandwiching `balancePool`'s +5.26% reprice | Out of scope (MEV), and profit scales strictly with the attacker's own position. |
| `uint112` overflow in `_update` | 1.8e17 base units vs 2¹¹²≈5.2e33. 16 orders of magnitude of headroom. |
| Uninitialized `targetPool == address(0)` making `_from == address(0)` match on mints | Real latent brick (all mints revert while `transferStatus == false`), but it is a liveness/config issue with **no attacker gain**; not reachable now (`targetPool` is set on both). |
| `feeReceiver == targetPool` inflating pool balance | Explicitly guarded in PRO; CDAO routes the fee to a setter-less `deadAddress` constant. |
| Tampered OZ / PancakeSwap dependency | Byte-identical to upstream; both pairs share one codehash from the canonical factory. |
| Allowance/tax mismatch in `transferFrom` | Allowance and balance are both debited the full pre-tax `value`. Consistent. |
| `permit` / `DOMAIN_SEPARATOR` forgery on LP tokens | Canonical PancakeERC20; correct typehash, nonce increment, and `recoveredAddress != address(0)` check. |

## 6. Material risks that do NOT clear the brief's gate

Excluded because they require privileged keys, but they are live and protocol-scale.

**6.1 — Uncapped mint, permanently delegated.** `ProToken.sol:277`
```solidity
function mint(address _to, uint256 _amount) external {
    if(msg.sender != treasury) revert Unauthorized();
    _mint(_to, _amount);
}
```
No cap, no schedule. `treasury` is `0xf9074b5c…`, an ERC-1967 proxy upgradeable by a **single EOA** (`0x98b3534f…`). Because `owner` is renounced to `0xdEaD`, **`setTreasury` can never be called again** — this delegation is irreversible. Minting PRO and selling into the PRO/USDT pool drains up to **$44.46M**. This is the single largest exposure in the codebase.

**6.2 — CDAO is in a buy-disabled state right now.** `transferStatus == false`. Confirmed live: buys revert `Disabled()`, and `pair.burn()` reverts on its CDAO leg for any non-whitelisted recipient, so **LP redemption is blocked** — ~**$5.43M** of PRO is immobilised. Selling *into* the pool still works (the pair only moves PRO outward), so the three whitelisted addresses can transact freely while everyone else is locked out. `0xc2D8595F…` is whitelisted on **both** tokens and holds 59.16M CDAO + 326,135 PRO (~$19.6M).

**6.3 — CDAO `setSellRates` is `onlyOwner` with no cap.** `CToken.sol:137` — unlike PRO's `onlyGovernance` + `≤3000`. Setting `sellRatio ≥ 10000` makes `sellfeeAmount >= _amount` true for every sale, so `revert InvalidRatio()` fires on **all** sells: a complete honeypot, flippable by one EOA.

**6.4 — Renunciation froze the wrong knobs.** `targetRatio` is pinned at its **5% maximum** and the whitelist is pinned permanently. `balancePool()` therefore burns 36,947 PRO (5% of the pool) every 6 hours indefinitely — a ~+5.26% price ratchet per call, transferring value from LPs to holders, with the two frozen whitelisted addresses permanently exempt from the sell tax.

**Minimal fixes:** cap `mint` with a per-period allowance and an absolute ceiling; make `transferStatus` one-way (`false → true` only) so trading cannot be re-disabled after launch; bound `CDaoToken.setSellRates` (`≤3000`) and move it to `onlyGovernance`; require `targetRatio` changes to be timelocked before renouncing ownership.

## 7. Assumptions & limitations

- **Not audited (outside this repository):** the four ERC-1967 implementations behind `governance`, `treasury` and `feeReceiver` — `0xe6fa68ba…` (exposes `mint(address,uint256)`, Ownable+UUPS), `0xfdbf6f70…` (`balancePool()`, `initialize(address)`), `0x42a7ecba…` (`exec()`, AccessControl, router `swapExactTokensForTokensSupportingFeeOnTransferTokens`), `0xd50eda29…` (`mint(uint256,uint256)`, pair/router calls). Selectors were recovered from bytecode; sources are unverified. **This materially bounds the verdict:** if any of these exposes a permissionless path that forwards a call to `Token.mint()`, finding 6.1 becomes an unprivileged, protocol-scale drain and would be the top finding of this audit. I could not rule that out from this repository alone, and recommend it as the immediate next step.
- Two PRO-whitelisted addresses are permanently tax-exempt sellers. If either proxy exposes a permissionless forwarding path, the 2.5% sell tax is bypassable by anyone routing through it. Tax bypass alone is not protocol-scale, so this does not change the verdict.
- USDT (`0x55d398…`) is assumed to be the standard 18-decimal BSC implementation (no fee-on-transfer, no rebase). It is. Findings would not change under hostile-token substitution, since the token contracts never read or trust an external token's return value.
- One methodological note: an early `eth_getLogs` sweep silently swallowed RPC range errors and wrongly suggested PRO's whitelist was empty. All whitelist claims above come from direct `whitelist(address)` calls, which are authoritative.
- No fork-simulation tooling (foundry/anvil) was available; conclusions rest on exhaustive branch enumeration plus live `eth_call` probes rather than executed exploit attempts.

## 8. Calibration

Zero qualifying findings is the honest result for this codebase, not an absence of effort. The custom code is ~200 substantive lines whose only non-standard mechanic — a split-transfer sell tax — is arithmetically conservative in the pool's favour, and it sits on top of an unmodified, heavily battle-tested AMM. The protocol's actual risk is concentrated entirely in privileged, irreversibly-delegated authority (§6) and in unaudited proxy implementations (§7), not in a logic defect an unprivileged attacker can reach.
