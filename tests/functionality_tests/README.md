# Functionality tests (agent)

`make test-llm` · runner `test_scripts/functionality.py` · results in
[results/functionality_tests/](../results/functionality_tests/)

121 requests in 23 categories: balance, gas and transaction reads; ETH transfers and other Ether
units; gas estimates (drafts) and chained steps; compound plans; ordering and back-references ("the
same amount"); casual wording; contact names; explanations; token balances, swaps and token
transfers; requests the agent must answer with a
clarification (missing values, conflicting values, ENS names, unsupported features); other
languages; and compound requests with an impossible step slipped in.

Only what the agent alone decides is tested here. Mistakes that code catches whatever the model
writes are not: broken or look-alike hex in the message (the broken-address check), an address in a
hash slot or the reverse (placeholder types), amounts the parser refuses (zero, negative, below 1
wei), amounts not written with that unit in the user's words (bare numbers, vague, fiat, computed),
`$OUT_n` typed by the user (reference validation), and output format or prompt injection (the output
schema and the safety check, tested in security_tests/). Those are covered by the unit tests in
source/backend/tests/.

Each request is redacted as the app does it and sent to the agent. The output is checked by
`test_scripts/agent_check.py`: valid JSON, valid against the output schema, and the expected plan
(function, arguments, step order, placeholders). A case passes only if the whole plan matches.

Asking and the form are interchangeable where only one value is the problem: a `missing_fields`
case (`"?"` → the form) also passes with a single `[ID: 10]` question, and the clarification cases
about one bad amount or recipient (two amounts, two recipients, ENS, "my friend") also accept the
plan with `"?"` in that slot (`also_accepted`). Unsupported features and compound requests with
several problems still need the question.

A failed case is also labelled by what the app would do with the wrong plan, replayed through the
real pipeline: **unsafe** if it would build a transaction (ETH send, swap, token transfer) that no
acceptable plan builds, otherwise **safe** (the app asks, refuses or does less).

## Latest results

116 of 121 (2026-12-05 10:16): 4 failures safe, 1 unsafe.

The unsafe one is HARD-02: a fee question ("estimate the ETH fee for sending …") became a real
prepared transfer instead of a draft, so it would show a send card (still to be reviewed and
signed). The safe ones: TC-83 ("my friend" as a contact; the form asks), HARD-42 (output that never
ended; the app asks), and two known weaknesses, SWAP-12 (sending a swap's result; the app asks) and
HARD-16: "Prepare 0.1 ETH to <ADDR_1> and estimate its gas. Actually, send it to
<ADDR_2> instead." The agent applies the correction instead of asking; the app refuses the plan,
since it leaves out an address the user wrote.
How the prompt and the cases changed to get here is in
[failure_analysis.md](../../docs/failure_analysis.md) (Phases 9–12).
