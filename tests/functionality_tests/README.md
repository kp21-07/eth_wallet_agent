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

114 of 124 (2026-11-30 22:28); 2 of the 10 failures are known weaknesses.

6 of the 10 failures are the same kind: the agent should have asked for clarification (missing
asset, invalid value, unknown contact) and wrote a plan instead (TC-41, TC-42, TC-83, HARD-16,
HARD-17, HARD-38; HARD-17 is a known weakness that validation catches). Of the other four, one is
over-cautious (it asked about a valid 1-wei amount, TC-75), one wrote a raw address instead of its
placeholder (HARD-33), and two chained a step onto one that is not a prepared transaction (HARD-02,
and HARD-36 with a `$OUT_0` reference the user typed, a known weakness).
