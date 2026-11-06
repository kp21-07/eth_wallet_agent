# MP2: Access Layer for AI and Ethereum Wallets

## Overview
Build an access layer connecting an existing open-source LLM to an Ethereum wallet. The system will interpret natural-language requests, prepare transactions, enforce permissions, and execute only actions explicitly authorised by the user.

## Proposed Workflow

1. **User input.** The user types a request, e.g. "send 0.1 ETH to 0xabab…".

2. **Filtering LLM (local).**
   - Replaces personal data with typed placeholders (`<ADDR_1>`, `<NAME_1>`) and keeps the mapping locally.
   - Drops private keys and seed phrases.
   - Flags likely prompt injection.

3. **Open-source LLM.** It sees only the redacted text and outputs one JSON proposal: `{"function_index": 1, "arguments": {"recipient": "<ADDR_1>", "amount": "0.1"}}`.

4. **Substitution.** Plain code fills the real values back in from the local mapping, only into fields of the matching type.

5. **Provenance flag.** If untrusted content (web page, document, tool output) was in the model's context, the request is marked `tainted`.

6. **Approval layer: validate.**
   - Parse the JSON strictly and reject extra fields.
   - Validate the arguments and convert them to canonical values.
   - Check policy: allowed function, chain, per-transaction limit, daily limit, allow- and blocklists.
   - Reads (balance, gas) run immediately and return the result.
   - A send creates an expiring, single-use approval request bound to the exact action, sender and chain.

7. **Clarification loop.** If a field is missing or invalid, the user is asked for it. Their answer re-enters at step 1.

8. **User approval.** The user sees the summary, the full recipient address, any provenance warning and the action hash, then approves or rejects. The system executes only the stored action. It checks the hash, the expiry, that the approval is unused, and that the wallet account and chain are unchanged. It re-checks policy and reserves the spend against the daily limit.

9. **Wallet signing.** The wallet API passes the transaction to MetaMask. MetaMask shows its own confirmation, signs, and broadcasts to the network.

10. **Result.** MetaMask returns the transaction hash. The spend is recorded in the ledger and the audit log, and the Ethereum API checks the receipt using the hash.
## Tasks Assigned

| Member | Task |
|---|---|
| R | UI/UX, Frontend integration |
| P | Approval Layer,UI/UX |
| S | Input Filtering, Adversarial input and prompt-injection testing |
| D | Open-Source LLM Integration, Agent and tool-calling implementation |
| V | System Prompts | Transaction schemas, clarification and structured outputs |
| K | Signing & Ethereum Interface, Wallet integration and transaction execution |

## Dependencies to keep in mind

| From | To | What needs to be agreed upon |
|---|---|---|
| Input Filtering | LLM | Format of filtered user input |
| LLM | Approval Layer | Transaction JSON schema |
| Approval Layer | Wallet | Validated transaction parameters |
| Wallet | UI | Transaction hash and execution status |
| Approval Layer | UI | Approval requests, rejection reasons and clarification |

## Expected Timeline

### Phase 1 (Nov 4 - Nov 10)

| Member | Tasks | Expected Deliverable |
|---|---|---|
| R | UI/UX design, frontend structure, user interaction flows | Basic frontend |
| P | Approval Layer design, permission rules, approval/rejection mechanism | Initial Approval Layer |
| S | Input filtering, sanitisation, malicious input detection | Input Filtering Module |
| D | AI moedl setup and integration, model inference and API interface | Working LLM interface |
| V | System prompts, transaction JSON schema, clarification handling | Finalised prompts and output schema |
| K | Wallet integration, Ethereum testnet setup, transaction construction and signing | Basic wallet integration |

### Phase 2 (Nov 11 - Nov 25) [Exam Time]

| Member | Tasks | Expected Deliverable |
|---|---|---|
| R | Integrate frontend with backend, display transaction proposals and approval status | Functional UI |
| P | Integrate Approval Layer with LLM output and wallet interface | Working approval workflow |
| S | Integrate filtering with the LLM pipeline, test malicious inputs | Integrated filtering |
| D | Integrate LLM with filtering and external tools, implement agent workflow | Working LLM agent |
| V | Refine system prompts, handle ambiguous requests and malformed outputs | Reliable structured outputs |
| K | Integrate wallet with Approval Layer, implement signing and transaction submission | End-to-end Ethereum execution |

### Phase 3 (Nov 26 - Dec 03)

| Member | Tasks | Expected Deliverable |
|---|---|---|
| R | UI improvements, error handling, transaction history, Help with security testing and failure analysis | Final frontend |
| P | Test permission enforcement, spending limits, transaction tampering and approval bypasses | Validated Approval Layer |
| S | Refine prompts, test edge cases and document model behaviour | Final system prompts |
| D | Optimise LLM interactions, test tool calling and analyse model failures | Reliable agent |
| V | Test signing security, transaction execution, failure handling and wallet independence | Stable blockchain integration |
| K | Conduct prompt-injection, malicious input and information extraction tests | Security test results |

## Tech Stack

| Component | Proposed Technology |
|---|---|
| Frontend | React Native |
| Backend | Python / FastAPI or TypeScript |
| LLM | TBD |
| LLM Inference | TBD |
| Blockchain | Anvil |
| Wallet | MetaMask |
| Blockchain Interaction | web3.py / ethers.js |

## Non-negotiable System Design Principles

- Private keys and seed phrases must never be exposed to the LLM.
- The LLM must not have direct access to wallet signing capabilities.
- Model-generated outputs must never be trusted without independent validation.
- The Approval Layer must enforce permissions independently of the LLM.
- User approval must be tied to the exact transaction being signed.
- External resources must be treated as untrusted.
- No transaction should execute without the required user authorisation.
- Core signing and permission checks must remain under user control.

## Expected Deliverables

- Working prototype with clarification and approval workflows.
- System architecture and information-flow diagram.
- Automated security and functionality tests.
- Test results and failure analysis.
- Open-source GitHub repository with setup instructions and documentation.
- Demonstration video.
