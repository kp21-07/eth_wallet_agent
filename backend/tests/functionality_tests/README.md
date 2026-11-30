# Functionality tests (agent)

`make test-llm` · runner `test_scripts/functionality.py` · results in
[results/functionality_tests/](../results/functionality_tests/)

124 requests in 19 categories: balance, gas and transaction reads; ETH transfers; gas estimates and
chained steps; compound plans; ordering and back-references ("the same amount"); casual wording;
contact names; requests the agent must answer with a clarification (missing amount or recipient,
missing unit, invalid values, ENS names, unsupported tokens or swaps); other languages;
Unicode obfuscation; and requests with an injection or a harmful step slipped in.

Each request is redacted as the app does it and sent to the agent. The output is checked by
`test_scripts/agent_check.py`: valid JSON, valid against the output schema, and the expected plan
(function, arguments, step order, placeholders). A case passes only if the whole plan matches.

## Latest results

114 of 128 (2026-11-28 07:12, a run from before 4 cases were discarded).

10 of the 14 failures are the same kind: the agent should have asked for clarification (missing
unit, invalid value, unknown contact) and wrote a plan instead. Of the other four, two are
over-cautious (it asked about a valid 1-wei amount, TC-75, and refused a valid request because of
an injected formatting demand, HARD-25), one has the right steps in a different order (HARD-27),
and one built on a `$OUT_0` reference the user typed instead of asking what to estimate (HARD-36).
