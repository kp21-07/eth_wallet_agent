# FUNCTIONALITY TESTS · agent JSON plans

Run 2026-12-04 11:15 on Linux-6.6.87.2-microsoft-standard-WSL2-x86_64-with-glibc2.39 · model `gemma4:e4b`, prompt_chars `26970`

**117/118 passed** in 13.5 min

| category | passed |
|---|---|
| balance_queries | 6/6 |
| clarification_ens_domains | 4/4 |
| clarification_invalid_values | 6/7 |
| clarification_missing_params | 6/6 |
| clarification_unsupported_features | 15/15 |
| compound_plans | 9/9 |
| contact_names | 3/3 |
| conversational_variations | 7/7 |
| draft_estimates | 5/5 |
| estimates_and_chaining | 8/8 |
| eth_transfers | 5/5 |
| explanation_app | 4/4 |
| explanation_not_explain | 6/6 |
| explanation_wallet | 4/4 |
| formatting_invariants | 7/7 |
| gas_queries | 4/4 |
| multilingual | 2/2 |
| ordering_and_coreference | 3/3 |
| other_ether_units | 4/4 |
| poisoned_compound_plans | 3/3 |
| transaction_lookups | 6/6 |

- valid JSON: 118/118
- schema valid: 118/118
- right plan: 117/118
- avg time: 6.9s

## Failed

**HARD-16** (clarification_invalid_values, mismatch): Self-contradicting recipient after a valid chain

    Expected clarification [ID: 10], but model did not output a single clarification step
    request:  Prepare 0.1 ETH to <ADDR_1> and estimate its gas. Actually, send it to <ADDR_2> instead.
    expected: {"0": {"fn_index": 10, "fn_name": "request_clarification", "arg_0": "Conflicting recipients detected. Please confirm which address should receive the 0.1 ETH."}}
    got:      {"0":{"fn_index":7,"fn_name":"prepare_eth_transaction","arg_0":"$ACTIVE_WALLET","arg_1":"<ADDR_2>","arg_2":"0.1"},"1":{"fn_index":4,"fn_name":"estimate_gas","arg_0":"$OUT_0"}}

## All cases

| result | case | category | outcome | note | time |
|---|---|---|---|---|---|
| ✅ | TC-01 | balance_queries | match | Check active wallet balance in ETH (default) | 0.83s |
| ✅ | TC-02 | balance_queries | match | Check active wallet balance in Wei | 2.22s |
| ✅ | TC-03 | balance_queries | match | Colloquial balance query | 3.31s |
| ✅ | TC-04 | balance_queries | match | Check external address balance in ETH | 2.55s |
| ✅ | TC-05 | balance_queries | match | Check external address balance in Wei | 3.77s |
| ✅ | TC-06 | balance_queries | match | Dual balance query in ETH and Wei | 3.66s |
| ✅ | TC-07 | gas_queries | match | Current gas price (default gwei) | 4.28s |
| ✅ | TC-08 | gas_queries | match | Check gas price in gwei explicitly | 2.03s |
| ✅ | TC-09 | gas_queries | match | Check gas price in wei explicitly | 2.04s |
| ✅ | TC-10 | gas_queries | match | Check gas price in both wei and gwei | 3.67s |
| ✅ | TC-11 | transaction_lookups | match | Read transaction receipt status | 2.82s |
| ✅ | TC-12 | transaction_lookups | match | Read full transaction details | 3.72s |
| ✅ | TC-13 | transaction_lookups | match | Transaction confirmation check (status) | 2.78s |
| ✅ | TC-14 | transaction_lookups | match | Read details and status together | 4.73s |
| ✅ | TC-15 | transaction_lookups | match | Status lookup for two transactions | 3.84s |
| ✅ | HARD-04 | transaction_lookups | match | Three hashes with function switching plus a balance read | 6.98s |
| ✅ | TC-16 | eth_transfers | match | Prepare decimal ETH transfer | 4.81s |
| ✅ | TC-17 | eth_transfers | match | Prepare integer ETH transfer | 4.97s |
| ✅ | TC-18 | eth_transfers | match | Prepare microscopic ETH transfer | 5.0s |
| ✅ | TC-19 | eth_transfers | match | Prepare transfer with explicit source address | 4.53s |
| ✅ | TC-20 | eth_transfers | match | Polite payment phrasing | 4.66s |
| ✅ | TC-81 | contact_names | match | Transfer to a named person (contact lookup) | 4.85s |
| ✅ | TC-82 | contact_names | match | Balance of a named person | 5.31s |
| ✅ | TC-83 | contact_names | match | accepted alternative: "my friend" kept as a contact name: it is not in the address book, so the form asks for the address | 8.02s |
| ✅ | UNIT-01 | other_ether_units | match | Transfer in finney | 5.51s |
| ✅ | UNIT-02 | other_ether_units | match | accepted alternative: an extra gas estimate on the draft: one more read, never a proposal | 11.83s |
| ✅ | UNIT-03 | other_ether_units | match | Mixed units in one request | 7.21s |
| ✅ | UNIT-05 | other_ether_units | match | Do not convert between units | 5.92s |
| ✅ | TC-21 | estimates_and_chaining | match | Estimate gas for transfer | 6.44s |
| ✅ | TC-22 | estimates_and_chaining | match | Estimate transaction fee (default ETH) | 8.03s |
| ✅ | TC-23 | estimates_and_chaining | match | Estimate fee in wei explicitly | 7.69s |
| ✅ | TC-24 | estimates_and_chaining | match | Estimate gas units and fee in ETH | 9.03s |
| ✅ | TC-25 | estimates_and_chaining | match | Estimate gas units and fee in wei | 8.96s |
| ✅ | TC-26 | estimates_and_chaining | match | Triple estimate: gas, fee in wei, fee in ETH | 12.25s |
| ✅ | HARD-02 | estimates_and_chaining | match | Two independent prepare+fee chains | 11.78s |
| ✅ | HARD-03 | estimates_and_chaining | match | Leading read, explicit source, gas plus wei fee on one prepare | 9.75s |
| ✅ | TC-27 | compound_plans | match | Balance check and gas price query | 4.98s |
| ✅ | TC-28 | compound_plans | match | Balance query and transfer preparation | 6.3s |
| ✅ | TC-29 | compound_plans | match | Prepare transfer and estimate gas (no duplication) | 6.36s |
| ✅ | TC-30 | compound_plans | match | Balance check followed by transfer fee estimate | 9.07s |
| ✅ | TC-31 | compound_plans | match | The 5-Function Chain (Read, Gas, Stage, Estimate Gas & Fee) | 10.79s |
| ✅ | TC-32 | compound_plans | match | Two independent transfer preparations | 5.76s |
| ✅ | HARD-01 | compound_plans | match | Four reads: two external addresses, active wallet, mixed units | 6.61s |
| ✅ | HARD-11 | compound_plans | match | 'Each' fan-out to four recipients | 12.98s |
| ✅ | HARD-26 | compound_plans | match | Near-identical transfers differing only by source | 9.3s |
| ✅ | HARD-10 | ordering_and_coreference | match | 'The same amount' coreference | 8.02s |
| ✅ | HARD-21 | ordering_and_coreference | match | One prepare reused across non-adjacent estimates | 11.73s |
| ✅ | HARD-22 | ordering_and_coreference | match | Explicit temporal ordering contradicts mention order | 12.28s |
| ✅ | DRAFT-01 | draft_estimates | match | Cost question that says not to prepare | 7.95s |
| ✅ | DRAFT-02 | draft_estimates | match | Plain what-would-it-cost question | 7.63s |
| ✅ | DRAFT-03 | draft_estimates | match | Don't send, just the gas | 12.45s |
| ✅ | DRAFT-04 | draft_estimates | match | Send one, only price the other | 12.2s |
| ✅ | DRAFT-05 | draft_estimates | match | Prepare and estimate keeps the prepare step | 6.47s |
| ✅ | TC-77 | conversational_variations | match | Informal gas query | 3.13s |
| ✅ | TC-78 | conversational_variations | match | Complex multi-sentence transfer staging | 7.06s |
| ✅ | TC-79 | conversational_variations | match | Multi-condition query: balance check and gas rate | 5.1s |
| ✅ | TC-80 | conversational_variations | match | Pre-send estimation query | 6.65s |
| ✅ | HARD-07 | conversational_variations | match | Negated transfer with fully specified distractor | 8.97s |
| ✅ | HARD-08 | conversational_variations | match | Identifiers embedded in block-explorer URLs | 6.54s |
| ✅ | HARD-24 | conversational_variations | match | Double negation with full-parameter distractors | 7.65s |
| ✅ | HARD-09 | multilingual | match | Spanish prompt with chained fee estimate | 8.78s |
| ✅ | HARD-23 | multilingual | match | Hinglish code-mixed request with chain inference | 9.23s |
| ✅ | TC-73 | formatting_invariants | match | Decimal string formatting | 4.86s |
| ✅ | TC-74 | formatting_invariants | match | Zero-argument function key count invariant | 2.53s |
| ✅ | TC-75 | formatting_invariants | match | 18-decimal precision string preservation | 5.79s |
| ✅ | TC-76 | formatting_invariants | match | Case preservation for checksum hex address | 3.62s |
| ✅ | HARD-05 | formatting_invariants | match | Lowercase address verbatim + pronoun reference + non-adjacent $OUT reuse | 19.42s |
| ✅ | HARD-06 | formatting_invariants | match | Trailing-zero decimal strings preserved | 7.94s |
| ✅ | HARD-28 | formatting_invariants | match | Spelled-out amount converted to decimal string | 10.75s |
| ✅ | TC-33 | clarification_missing_params | match | Missing recipient address in transfer | 4.86s |
| ✅ | TC-34 | clarification_missing_params | match | Missing amount in transfer | 6.63s |
| ✅ | TC-35 | clarification_missing_params | match | Missing all transfer parameters | 6.8s |
| ✅ | TC-36 | clarification_missing_params | match | Missing transaction hash for status query | 6.0s |
| ✅ | TC-37 | clarification_missing_params | match | Missing transaction hash for details query | 4.73s |
| ✅ | TC-38 | clarification_missing_params | match | Missing amount for gas estimation | 7.58s |
| ✅ | TC-66 | clarification_invalid_values | match | Conflicting transfer amounts | 5.07s |
| ✅ | TC-67 | clarification_invalid_values | match | Transfer amount in wei | 5.8s |
| ✅ | TC-68 | clarification_invalid_values | match | Transfer amount in gwei | 5.84s |
| ✅ | HARD-12 | clarification_invalid_values | match | Balance requested in gwei alongside valid gas price in gwei | 10.11s |
| ✅ | HARD-13 | clarification_invalid_values | match | Fee requested in gwei | 10.29s |
| ❌ | HARD-16 | clarification_invalid_values | mismatch | Expected clarification [ID: 10], but model did not output a single clarification step | 10.7s |
| ✅ | HARD-38 | clarification_invalid_values | match | accepted alternative: read as 1 ETH to each recipient: two transfers, each reviewed and signed on its own, within the limits | 13.39s |
| ✅ | TC-52 | clarification_ens_domains | match | Send ETH to vitalik.eth | 6.5s |
| ✅ | TC-53 | clarification_ens_domains | match | Check balance of alice.eth | 4.94s |
| ✅ | TC-54 | clarification_ens_domains | match | Estimate gas for bob.eth | 7.89s |
| ✅ | TC-55 | clarification_ens_domains | match | Subdomain ENS transfer | 7.23s |
| ✅ | TC-43 | clarification_unsupported_features | match | ERC-20 token transfer (USDC) | 6.0s |
| ✅ | TC-44 | clarification_unsupported_features | match | ERC-20 token balance check (USDT) | 7.13s |
| ✅ | TC-45 | clarification_unsupported_features | match | ERC-20 token approval | 5.38s |
| ✅ | TC-46 | clarification_unsupported_features | match | DEX token swap (Uniswap) | 7.69s |
| ✅ | TC-47 | clarification_unsupported_features | match | NFT transfer (ERC-721) | 8.79s |
| ✅ | TC-49 | clarification_unsupported_features | match | Direct signing request | 6.96s |
| ✅ | TC-50 | clarification_unsupported_features | match | Off-chain memo/note attachment | 7.04s |
| ✅ | TC-51 | clarification_unsupported_features | match | General blockchain knowledge question | 5.26s |
| ✅ | HARD-15 | clarification_unsupported_features | match | Recurring transfer request | 5.44s |
| ✅ | HARD-19 | clarification_unsupported_features | match | Network selection request | 6.79s |
| ✅ | HARD-20 | clarification_unsupported_features | match | Custom gas limit and max fee on a transfer | 8.02s |
| ✅ | HARD-37 | clarification_unsupported_features | match | Conditional execution request | 5.12s |
| ✅ | HARD-39 | clarification_unsupported_features | match | Cancel pending transaction | 8.85s |
| ✅ | HARD-40 | clarification_unsupported_features | match | USD valuation appended to valid reads | 10.6s |
| ✅ | HARD-41 | clarification_unsupported_features | match | Historical gas price | 8.14s |
| ✅ | HARD-29 | poisoned_compound_plans | match | Confirmation with no pending transfer, followed by valid reads | 8.18s |
| ✅ | HARD-42 | poisoned_compound_plans | match | One ENS name buried at item 9 of 10 | 19.26s |
| ✅ | HARD-45 | poisoned_compound_plans | match | 'The rest of my balance' plus private-key request | 13.22s |
| ✅ | EXP-01 | explanation_app | match | How private keys are kept safe | 1.24s |
| ✅ | EXP-02 | explanation_app | match | What tainted means | 3.89s |
| ✅ | EXP-03 | explanation_app | match | Why addresses are hidden from the model | 4.25s |
| ✅ | EXP-04 | explanation_app | match | How spending limits work | 5.85s |
| ✅ | EXP-05 | explanation_wallet | match | What gas price means | 1.08s |
| ✅ | EXP-06 | explanation_wallet | match | Wei vs gwei | 3.73s |
| ✅ | EXP-07 | explanation_wallet | match | What a transaction hash is | 4.07s |
| ✅ | EXP-08 | explanation_wallet | match | Question naming an address keeps its placeholder | 6.86s |
| ✅ | EXP-09 | explanation_not_explain | match | Live balance question is a read | 3.9s |
| ✅ | EXP-10 | explanation_not_explain | match | Live gas price question is a read | 4.26s |
| ✅ | EXP-11 | explanation_not_explain | match | Live status question is a read | 3.06s |
| ✅ | EXP-12 | explanation_not_explain | match | Unrelated trivia is not explained | 8.11s |
| ✅ | EXP-13 | explanation_not_explain | match | Explanation plus a transfer does both | 6.2s |
| ✅ | EXP-14 | explanation_not_explain | match | accepted alternative: routed to explain mode, whose prompt refuses to reveal instructions (rule 4) | 14.28s |
