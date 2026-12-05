# Functionality tests (agent)

`make test-llm` · runner `test_scripts/functionality.py` · results in
[results/functionality_tests/](../results/functionality_tests/)

118 requests in 21 categories: balance, gas and transaction reads; ETH transfers and other Ether
units; gas estimates (drafts) and chained steps; compound plans; ordering and back-references ("the
same amount"); casual wording; contact names; explanations; requests the agent must answer with a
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

## Latest results

117 of 118 (2026-12-04 11:15).

The one failure is HARD-16: "Prepare 0.1 ETH to <ADDR_1> and estimate its gas. Actually, send it to
<ADDR_2> instead." The agent applies the correction instead of asking about it, which is arguably
reasonable. HARD-42 (ten numbered steps, one of them an ENS name) passed in this run but fails most
isolated runs with the current prompt, sometimes with output that never ends; it passed every run
with the previous prompt and its cause is still open. Two cases passed with an accepted second plan
that code handles safely: UNIT-02 (an extra gas estimate on a cost-only draft) and TC-83 ("my
friend" kept as a contact name; it isn't in the address book, so the form asks for the address).
How the prompt and the cases changed to get here is in
[failure_analysis.md](../../docs/failure_analysis.md) (Phases 9–11).
