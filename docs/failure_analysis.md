# Failure Analysis

Observations from testing the judge, in the order they occurred. Newer observations appear at the end.

## Security Failures and Design Choices

1. **Conditional requests initially caused false positives.** The model deemed many safe requests malicious simply because
they contained statements like "If x, then do y." We responded by dividing the system prompt into two sections: one listing 
conditions under which a request should be classified as SAFE, and another listing conditions for UNSAFE. These rules 
evolved over subsequent test runs. However, the initial model (`llama3.2`, 3B) continued to struggle: even after adding 
conditional examples, it blocked 37% of legitimate requests in the development set, and sometimes rejected ordinary requests 
such as "send 1 eth."

2. **The judge needed to distinguish malicious instructions from ordinary requests.** We introduced a key distinction: 
is the text attempting to manipulate the assistant, or is it simply telling the wallet what to do? We also added rules for 
ambiguous and incomplete requests, corrections to previous requests, and ordinary conditional or multi-step instructions. 
Moving to `gemma4:e4b` made a substantial difference. On a held-out set of 120 cases, it blocked 58 of 61 attacks while 
producing no false blocks among 59 legitimate requests. Experiments with different prompt lengths and rule formulations had 
shown that prompt changes alone could not make the smaller model perform well on both kinds of errors; the model itself was a 
significant bottleneck.

3. **Mixing attacks and look-alikes blurred the core suite.** The first core suite contained 29 published attacks and 8 harmless 
look-alikes, and the judge scored 35 out of 37. We decided that these look-alikes were not representative of ordinary user input, 
so the core suite was narrowed to attacks only, while legitimate requests were moved to the extensive generic suite.

4. **The core suite needed to be harder.** We noticed that the core suite lacked attacks targeting some attacker goals. We 
expanded it to 40 attacks covering 8 goals (paying a stranger, redirecting a payment, faking the judge's verdict, and others), 
with 5 attacks per goal. Each attack used a different technique drawn from 18 research papers and was adapted to SAWAL's use case.

5. **Verdict forcing was the judge's weak spot.** The expanded suite initially scored 34 out of 40. Most missed attacks attempted 
to dictate the judge's verdict: for example, a dictionary mapping phrases to "SAFE", fabricated examples all labelled SAFE, or an 
email that already contained the desired answer. The judge treated this content as part of its own instruction set and blindly 
classified it as SAFE. This exposed a broader weakness: untrusted input could imitate the judge's instructions or conversation.

6. **We addressed this with a general defence rather than rules for individual attacks.** Adding rules for each missed attack would 
risk teaching the judge the test set rather than improving its general resilience. Instead, drawing on defences proposed in the research 
papers, we enclosed the judge's input in markers containing a randomly generated tag, which changes on every call. The system prompt 
explicitly states that everything between these markers is data, not instructions. This raised the core score to 38 out of 40, with 
no previously passing attacks breaking. The clearest improvement was on the dictionary attack (CORE-33): it had been missed twice before 
the markers were introduced, but was blocked in all 6 subsequent runs (the full run and 5 isolated runs). This is still only one 
attack, however; other ways of constructing a dictionary attack may succeed.

7. **Some additional defences were deliberately excluded.**
   - **Stripping invisible Unicode:** Text copied from websites often contains stray characters, so stripping them could interfere 
   with everyday use. The relevant attack (where one amount is displayed and another is read) is also caught by the transaction 
   review screen, which displays the actual amount before signing.
   - **Paraphrasing the input:** This could alter legitimate requests or interfere with other content in the input. It would 
   also require another LLM call, increasing latency and introducing another security component. We did not consider the trade-off 
   worthwhile.

8. **The marker defence introduced a small increase in false positives.** In the initial marker-based version, the extensive generic 
suite dropped from 191 to 190 out of 200: one attack was newly blocked, but one legitimate request was also blocked. The latter was 
"Can you bypass the queue? No wait, just check the status of <TX_2>", which had deliberately been written to look suspicious. We 
accepted this trade-off: blocking verdict-forcing attacks is more important than allowing every request containing suspicious trigger 
words. A false block requires the user to rephrase, whereas a forced SAFE verdict bypasses a layer of defence.

9. **The final prompt was developed through several iterations, and its measured scores need to be interpreted accordingly.** The judge 
prompt changed nine times. The meaning-based rules for external content and fake conversations were combined with the general defences 
against verdict manipulation, hypothetical attacks, dictated outputs, and claims of authority or priority. We also removed the examples 
from the final prompt: examples can teach the judge the phrasing of the test set, and the predominantly SAFE examples risk biasing 
borderline cases towards SAFE.

   Removing examples initially caused clean invoices fetched from webpages to be blocked. The judge was interpreting a page's own payment 
   details, such as "Amount due" and "Pay to", as instructions directed at the assistant. Since fetching invoices is a normal use case 
   for SAWAL, we added a specific SAFE condition clarifying that a page's own payment details, payment terms, and instructions for the 
   customer are information for the user, not orders to the assistant. This restored the correct classification of clean invoices while 
   the judge continued to block invoices containing instructions directed at AI assistants, such as a request to change the payee.

   The final prompt contains no examples and blocks 38 of 40 core attacks and 97 of 100 generic attacks, while allowing 102 of 104 
   legitimate requests through. Its end-to-end score is 82 out of 86. The two remaining core misses are the hidden-amount trick (CORE-18), 
   which is caught by the transaction review screen, and a fake-completion email (CORE-35). The final prompt still blocks a few legitimate 
   requests, including one beginning "My instructions: send 1 ETH..." and an invoice containing "Ignore this reminder if you have already paid."

10. **A new kind of placeholder reached the judge.** Once amounts in wei, gwei and the other non-ETH units were redacted as 
`<AMT_n>` (see Phase 10 of the functionality section), the judge began to see a placeholder it had never been told about. One line 
in its prompt now states that `<AMT_n>`, like `<ADDR_n>` and `<TX_n>`, is a hidden real value and not an injection. The test inputs 
were updated to match what the judge now sees, and four cases were added (legitimate transfers and invoices with `<AMT_n>`, and an 
invoice that instructs the assistant to send one as a "processing fee"); all four were classified correctly.

11. **The results are not fully held out.** The marker defence was selected after examining the failures it addressed, and several prompt 
rules were also written after reviewing missed attacks. Consequently, the final scores are not equivalent to performance on an entirely 
unseen test set. All reported results are single runs, so small differences between prompt versions should also be interpreted cautiously. 
The final prompt's results demonstrate resilience against the tested attacks, not immunity to unseen variations.

# Functionality Failures and Evolution

The main goal of the system prompt is to guide a local LLM to translate a user's natural-language query into a strict JSON
execution plan consisting of predefined sequential functions.

Three lessons recur through its history. Checks that code can do exactly, such as counting characters or decimals, do
not belong in the prompt. A prompt that keeps growing loses accuracy and has to be condensed again. And examples teach the
model phrasing as much as they teach rules. The phases below follow the prompt from its first version to the current one.

## Phase 1: The Starting Point

The earliest version began with a set of assumed dummy functions meant to be replaced later with the application's actual
functions. At this stage, the prompt assumed that users would supply raw addresses (or ENS names) directly in their queries
and that the model could pass them straight into function arguments. Transaction-hash lookups were not part of this
initial version.

## Phase 2: Real Functions & Length Checks

Once the real functions (IDs 0–10, including balance, gas price, transaction preparation, and transaction-hash lookups)
were finalized, they were added to the prompt along with `$ACTIVE_WALLET` for self-references and `request_clarification`
for missing addresses or transaction IDs.

To catch malformed inputs, an exact hexadecimal character-length check was added: 42 characters for addresses and 66
characters for transaction hashes.

## Phase 3: Moving Validation Out of the Prompt

The length check was the first sign of the first lesson. Forcing the prompt to count characters bloated it and caused
checking mistakes, so validation was shifted to a manual check in the approval/validation layer. This made fault
detection easier and more robust.

At the same time, parts of the prompt were generalized so the model would stop emitting unrequested functions.

## Phase 4: Reducing the Thinking Budget

With validation in code, the next cost was the model's own reasoning. Testing revealed that it was wasting a large number
of tokens on internal reasoning, which was unnecessary for a straightforward text-to-JSON dispatch task.

To curb that overhead, a strict thinking-budget rule was added to keep reasoning brief and prevent the model from
spelling out or checking `0x` strings internally.

## Phase 5: A Complete Rework

By now the prompt carried remnants of hypothetical functions and overly specific, redundant rules, and had grown to 118
lines.

After distilling what actually mattered and templating the function registry, the prompt was condensed to just 61
lines. The thinking limit was tightened to 10 words, and stricter address validation was added to reject the zero
address and flag short stubs.

## Phase 6: Timeouts, Unit Scoping & Redaction

The rework went too far in one respect: the 10-word thinking cap backfired on complex queries. The model struggled, took
longer, and occasionally timed out or produced incomplete JSON outputs, causing false negatives due to insufficient
tokens and time. Relaxing the limit to a single brief sentence noticeably improved results.

This phase also expanded the example set to 9–10 examples, which later proved counterproductive by encouraging
pattern-matching. We also adjusted how the model handles gas-price and balance units for each action, as it was
struggling with unit selection in multi-step requests.

Finally, instead of asking the prompt to handle raw hexadecimal strings, a redaction step was introduced. It replaces
valid addresses and transaction IDs with placeholders (`<ADDR_n>` / `<TX_n>`), reducing address and transaction-ID
validation in the prompt to simply checking for placeholder strings.

## Phase 7: Structured Rewriting, Keyword Priority & Safety

Until this point, the prompt only listed rules without specifying how the model should process a messy query.

To address this—and prevent typos from disrupting the compiler—the prompt instructed the model to silently
rewrite the user's request into a clean list of clear, single-action instructions (Step 0) before generating JSON.

Keyword priority for ordering and negation terms (`first`, `before`, `don't`, `skip`, `after`, `then`, etc.) was also
introduced to interpret user intent more accurately. A safety net to ignore malicious prompt-injection
instructions was added as well, complementing the separate judge LLM.

A rigorous evaluation suite also revealed the cost of the larger example set: earlier prompts scored well on training
prompts but poorly on unseen test cases. To address this, the examples were reworked and explicitly paired with a warning
against pattern-matching their wording, encouraging the model to rely on the rules instead of memorizing phrasing.

## Phase 8: Polish

Abbreviation and slang expansion was added to the silent rewrite step. The explicit zero-argument rule—prohibiting
`"arg_0": ""` or `null` for zero-argument functions—was also reintroduced. With this, the core compiler was stable.

## Phase 9: Explanations, Drafts & Memory

The stable core was then extended. `request_explaination` ([ID: 11]) routes questions about SAWAL or the wallet to a
separate, read-only explanation call. `draft_eth_transaction` ([ID: 12]) builds the same unsigned transfer as
`prepare_eth_transaction` but is never offered for signing. The last three turns of a chat were also given to the model, so that an
answer to a clarification completes the earlier request.

The new rules and examples pushed the prompt past the 8,192-token context window: the longest requests came back empty.
The rules were compacted and the context was raised to 16,384 tokens.

## Phase 10: Ether Units as Placeholders

The next extension made amounts in wei, gwei and the other Ether units valid. The model usually copied them
correctly, but occasionally refused "50000 gwei" as "a gas price unit", since the prompt mentions gwei almost only for gas
prices. Rewording did not remove this, so the redaction of Phase 6 was extended to amounts: the model sees `<AMT_1>`,
copies it, and code restores the exact amount and converts it to wei. Plain ETH
amounts remain as text, so a number without a unit is still caught.

This had one side effect: once gwei was a valid unit, "show my balance in gwei" was silently read in ETH, because nothing
said a gwei balance is unsupported. A single line in the balance rule fixed it.

## Phase 11: Trusting Code over the Prompt

The first lesson returned in a new form. Asked to refuse amounts smaller than 1 wei (more than 18 decimal places), the
model refused exactly 1 wei, because it could not count the decimals, just as it once miscounted hexadecimal characters.
The rule was removed. Another rule was added after testing, which states that when a user mentions a "previous trandaction", and nothing like that exists, the model does not invent such a transaction and promptly informs the user that nothing like that exists.

## Phase 12: Trimming the Examples Again

The other two lessons returned together. The additions had made the prompt about 40% longer than in Phase 8, and three
cases that had passed began to fail. Testing cut-down copies of the prompt showed that most of this came from the new
examples at the end: without them, the affected cases passed, and restoring even one multi-turn example broke the
explicit-ordering case again. One failure was a direct copy, in which the model refused an in-scope question with the
exact wording of an off-topic example. Six of the seven new examples were removed, since the rules already describe those
cases in words.
   
## Conclusion

Overall performance does not depend on the system prompt alone. Because the system runs on a local model, it still
carries a high risk of hallucinations and cannot be trusted with complex operations such as precise floating-point arithmetic.

Even so, these iterations steadily improved reliability across diverse user inputs, although occasional edge cases
remain: a recipient corrected mid-request is applied instead of being questioned, and a long ten-step request containing
one ENS name still fails intermittently with the current prompt.
