# biffd: test coverage of the Z specifications

This file records the partition and audit of `docs/specs/nats-relay.tex`
(daemon layer) and `docs/specs/session-model.tex` (daemon side), with `tests/`
as the test directory. The reports were authored by hand in the shape that
`z-spec partition` and `z-spec audit` validate and persist. The file replaces
an earlier hand-derived list.

The machine-readable reports sit beside the specifications:

| Report | Content |
|--------|---------|
| `nats-relay.partition.json`, `session-model.partition.json` | TTF partitions (accepted and rejected) for the daemon-layer operations |
| `nats-relay.audit.json`, `session-model.audit.json` | Each audited constraint, the test that covers it, or the suggested test if it has none |

The audit is scoped to the daemon layer and to the `Connection` and `Watcher`
lifecycle of `nats-relay.tex`, and to the daemon side of `session-model.tex`.
The `SessionStore` operations (`UpdateSession`, `DeleteSession`, `SetWall`,
`ClearWall`) and the structural and routing layers of `session-model.tex` are
outside it.

The audits map constraints to tests by inspection. A mapping does not
establish that a test passed or that the model covers every implementation
detail. See the verification record and known divergences below.

## Result

| Specification | Constraints audited | Covered | GAP |
|---------------|--------------------:|--------:|----:|
| `nats-relay.tex` | 32 | 32 | 0 |
| `session-model.tex` | 26 | 26 | 0 |

The [session audit](session-model.audit.json) maps restart and offline mail
to `test_durable_sessions.py`, shared summaries to `test_subscription.py`,
and current-run cleanup and expiry to `test_hook_end_review.py` and
`test_claude_expiry.py`. The hook and reconnect tests also check that a
refusal leaves session state unchanged.

The [relay audit](nats-relay.audit.json) maps daemon start, exit and
attachment to `test_daemon_layer.py`. A new session can dial to write its
presence row. Attaching another client does not require a second dial.
Only the last detach releases the subscriptions. The relay connection
survives detach; daemon exit resets it.

## Account admission

[Account admission](account-admission.tex) models a protected mailbox,
one queued exit and one resume. It assumes the verifier classifies
credentials correctly. It does not model key distribution or a host login.

| Operation | Partition | Expected result | Test |
|-----------|-----------|-----------------|------|
| ReadMail | Current signed proxy | Deliver only the addressed mail | `plugins/opencode/test/devin-mail.mjs` |
| RefuseRead | Plain client | No attachment | `test_plain_hello_cannot_claim_an_enrolled_mailbox` |
| RefuseRead | Start proof | No read or second connection | `test_start_proof_cannot_read_or_be_reused` |
| RefuseRead | Observer | No read | `plugins/opencode/test/devin-peer.mjs` |
| RefuseRead | Missing or wrong proxy proof | Refuse the request | `test_devin_selects_own_account_without_a_fixture_attachment` |
| Resume | New run | Reject earlier proxy | `test_proxy_reconnect_cannot_reopen_a_different_mailbox` |
| FinishEnd | Current run | Remove the session | `test_devin_selects_own_account_without_a_fixture_attachment` |
| RefuseEnd | Resume ahead of queued end | Preserve the resumed session | `test_end_queued_behind_resume_cannot_close_the_successor` |

Run `make fuzz prob SPEC=docs/specs/account-admission.tex`. ProB analysed
35 states and fired 80 transitions. Both negative controls violate
`unsafe = 0`. Reproduce each independently from the repository root:

```sh
sed '/{ReadMail}/,/{RefuseRead}/{/  evidence = proxyProof /d;}' docs/specs/account-admission.tex > .tmp/unsafe-read.tex
make fuzz prob SPEC=.tmp/unsafe-read.tex
sed '/{FinishEnd}/,/{RefuseEnd}/{/  active = original /d;}' docs/specs/account-admission.tex > .tmp/unsafe-end.tex
make fuzz prob SPEC=.tmp/unsafe-end.tex
```

The first admits `Init(claim) -> ReadMail` without a proxy proof. The
second admits `Init -> Resume -> FinishEnd` for the original exit. ProB
may detect the violation during animation before exhaustive checking.

## Proxy registration during shutdown

[Proxy registration](proxy-registration.tex) separates a visible record
under cleanup from one that can still issue a reference. It models one
successful hook and one reconnect, not account selection or failed cleanup.
The following partitions map to `tests/test_plugins/test_devin_reconnect.py`:

| Decision | Session state | Expected result | Test |
|----------|---------------|-----------------|------|
| Confirm | Running | Issue a reference | `test_proxy_reconnect_cannot_reopen_a_different_mailbox` (setup) |
| Confirm | Cleanup in progress | Wait, then refuse after removal | `test_start_cannot_confirm_a_session_already_ending` |
| Attach | Running | Accept the current reference | `test_proxy_reconnect_cannot_reopen_a_different_mailbox` (HTTP and WebSocket) |
| Attach | Removed before lookup | Refuse without creating a record | Same test, `end` |
| Attach | Removed after lookup | Refuse without creating a record | Same test, `inflight` |

Run `make fuzz prob SPEC=docs/specs/proxy-registration.tex`. ProB visited
all 14 states and fired 29 transitions with no invariant violation.
To reproduce the two negative controls, change only the indicated guard
in a scratch copy and run the same checks against that copy:

- In `Confirm`, replace `phase = running` with `phase \neq gone`.
  ProB finds `BeginEnd; Confirm` with `reply = issued` and `unsafe = 1`.
- In `Attach`, remove the `phase = running` line.
  ProB finds `Confirm; Resolve; BeginEnd; Attach` with `link = joined`
  and `unsafe = 1`.

## Verification record

Run with `probcli -model_check -strict -p DEFAULT_SETSIZE 1 -p MAXINT 4`
(2026-11-26).

| Spec and scope | Result |
|----------------|--------|
| `session-model.tex`, gate scope (1 session, 1 run, 1 connection) | 2,342 states, all visited, 0 invariant violations; `HelloNewRun` and `RequestReplacedRun` not reached at this scope |
| `session-model.tex`, `-card RUN 2 -card CONN 2` | 15,098 states, 170,079 transitions (after `ReadUnread` and `SessionEnd` were corrected to guard on the calling connection), all visited, 0 invariant violations; every daemon operation covered |
| `nats-relay.tex`, `-card CLIENT 1`, full counters (`maxGeneration 3`, `maxEpoch 2`, `maxRestarts 2`) | 1,610,778 states, 20,314,058 transitions, all visited, 0 invariant violations, all 30 operations covered (`-mc 2000000`, about 8 minutes, 7.4 GB); measured before `ResetInfrastructure` was removed and not re-run since |
| `nats-relay.tex`, `-card CLIENT 1`, `maxGeneration 2`, `maxEpoch 1`, `maxRestarts 1` | 177,118 states, 1,874,410 transitions, all visited, 0 invariant violations, all 29 operations covered (1,959,126 transitions and 30 operations before `ResetInfrastructure` was removed; the state count is unchanged because the operation was a self-loop); CTL `AG(attached /= {} => EF(attached /= {} & connState = connected & every subGen(k) = generation))` TRUE |

The 87,482-state `session-model.tex` figure quoted earlier was not reproduced;
these runs use one alias (ALIAS=1). The CTL run for invariant 5 did not finish
on the full counters; the reduced-counter result is TRUE and was not checked
for vacuity.

The predicates of `Connection`, `SessionStore`, `Watcher`, `DaemonLayer` and
`DaemonSide` live in separate `...Inv` schemas: an operation written with a
delta on a schema that carries predicates gets them as guards, so ProB never
reports a break.

Negative controls (temporary mutant operations, run, then discarded; each
model run at `-card CLIENT 1` with the reduced counters):

| Mutant | ProB result |
|--------|-------------|
| `MutClientOpensHandle`: `c? in attached`, `holdsHandle' = holdsHandle \cup {c?}` | `COUNTER EXAMPLE FOUND` after 3 states: `INITIALISATION, ClientAttach(CLIENT1), MutClientOpensHandle(CLIENT1)`; `Invariant 9 is false: holdsHandle = {}` |
| `MutProvisionWhileDown`: at `disconnected`, set all three provisioned flags to `ztrue` | `COUNTER EXAMPLE FOUND` after 5 states: `INITIALISATION, EnsureConnectFailed, MutProvisionWhileDown`; `Invariant 5 is false: connState /= connected => kvProvisioned = zfalse & streamsProvisioned = zfalse & namesProvisioned = zfalse` |
| `ResetInfrastructure` with its guard `connState /= connected` removed (the operation no longer exists; this row records why it was dropped) | `COUNTER EXAMPLE FOUND` after 10 states: `INITIALISATION, EnsureConnected, ResetInfrastructure`; `Invariant 6 is false: connState = connected => kvProvisioned = ztrue & streamsProvisioned = ztrue & namesProvisioned = ztrue` |

The third row was a real finding, now closed (PL-1702). The relay method
`reset_infrastructure` cleared the cached handles and kept the connection, so
the code reached `connState = connected` with no handles. Its only stated
purpose was test cleanup and it had no callers. The method and its
`ResetInfrastructure` operation are removed; Invariant 6 is unchanged, so the
handle-validity predicate holds of every operation that remains.

## Known divergences between model and code

Each needs an owner ruling or a code change; none is closed by this PR.

| Divergence | Model | Code |
|------------|-------|------|
| A retired run reconnects | `HelloNewRun` reinstates any run id other than the current one, so `r1` can reclaim a session from `r2` | `Session.attach` refuses it, and `test_a_replaced_run_that_reconnects_is_refused_for_good` requires the refusal. Closing this needs a retired-runs component in `DaemonSide` |
| Fetched mail in memory | `durable` is the relay's unread count and survives `DaemonExit` | With NATS, `Methods._read` holds fetched, unacknowledged mail in process memory, outside that count, so the restart result does not cover it |
| Recovery claims | `DaemonExit` is enabled in every transport state, so the generic deadlock check cannot report a wedge and the subscription-liveness formula holds trivially through an exit | The transport model's recovery claims are evidenced by the frozen daemon-free variants, not by the extended model (see `nats-relay.tex`, Daemon Exit and Start) |

## Spec scope note

`session-model.tex` is model-checked at one session. It does not cover two
sessions, so "a request cannot act on another session's inbox" is not checked by
the model; that property needs a code test with two sessions
(`tests/test_daemon/test_sessions.py` has one for the shell/agent split).
