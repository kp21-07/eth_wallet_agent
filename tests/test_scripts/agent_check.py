import json
import re
from typing import Dict, Any, Tuple, List, Optional
from dataclasses import dataclass, field

# Dynamically ground against app.registry if available, otherwise use complete fallback
try:
    from app.registry import REGISTRY, BY_INDEX, ArgType
    FUNCTION_REGISTRY = {
        spec.index: (spec.name, len(spec.args))
        for spec in REGISTRY
    }
    _APP_REGISTRY_AVAILABLE = True
except ImportError:
    FUNCTION_REGISTRY = {
        0: ("read_balance_wei",             1),
        1: ("read_balance_eth",             1),
        2: ("read_gas_price_wei",           0),
        3: ("read_gas_price_gwei",          0),
        4: ("estimate_gas",                 1),
        5: ("estimate_transaction_fee_wei", 1),
        6: ("estimate_transaction_fee_eth", 1),
        7: ("prepare_eth_transaction",      3),
        8: ("read_transaction_details",     1),
        9: ("read_transaction_status",      1),
        10: ("request_clarification",       1),
        11: ("request_explanation",        1),
        12: ("draft_eth_transaction",       3),
        13: ("read_token_balance",          2),
        14: ("quote_swap",                  3),
        15: ("prepare_swap",                4),
        16: ("prepare_token_transfer",      4),
    }
    _APP_REGISTRY_AVAILABLE = False


# Steps whose output is a transaction an estimate may reference ($OUT_n).
PREPARE_INDEXES = {7, 12, 15, 16}


@dataclass
class EvaluationDetail:
    json_valid: bool = False
    schema_valid: bool = False
    strings_only: bool = False
    references_valid: bool = False
    clarification_short_circuit: bool = False
    semantic_match: bool = False
    passed: bool = False
    errors: List[str] = field(default_factory=list)
    parsed_json: Optional[Dict[str, Any]] = None


def evaluate_output(
    raw_output: str,
    test_case: Dict[str, Any],
    redactor: Optional[Any] = None
) -> EvaluationDetail:
    """Evaluates raw model output against JSON structural rules and the expected plan.

    Supports both direct raw outputs and privacy-preserving pipeline outputs (<ADDR_n> / <TX_n> placeholders).
    """
    detail = EvaluationDetail()

    if not raw_output or not isinstance(raw_output, str):
        detail.errors.append("Output is empty or None")
        return detail

    # 1. Parse JSON
    cleaned = raw_output.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()

    try:
        data = json.loads(cleaned)
        detail.json_valid = True
        detail.parsed_json = data
    except Exception as e:
        detail.errors.append(f"JSON parsing error: {e}")
        return detail

    if not isinstance(data, dict):
        detail.errors.append("Root value is not a JSON object")
        return detail

    if not data:
        detail.errors.append("Output is an empty JSON object")
        return detail

    # 2. Sequential keys check ("0", "1", ...)
    expected_keys = [str(i) for i in range(len(data))]
    if list(data.keys()) != expected_keys:
        detail.errors.append(f"Execution keys not sequential: found {list(data.keys())}, expected {expected_keys}")

    # 3. Step validation
    schema_errors = []
    strings_only = True
    references_valid = True

    for step_str, step_data in data.items():
        step_idx = int(step_str) if step_str.isdigit() else -1

        if not isinstance(step_data, dict):
            schema_errors.append(f"Step {step_str} is not an object")
            continue

        if "fn_index" not in step_data or "fn_name" not in step_data:
            schema_errors.append(f"Step {step_str} missing fn_index or fn_name")
            continue

        fn_idx = step_data["fn_index"]
        fn_name = step_data["fn_name"]

        if not isinstance(fn_idx, int) or isinstance(fn_idx, bool):
            schema_errors.append(f"Step {step_str} fn_index must be an int, got {type(fn_idx).__name__}")
            continue

        if fn_idx not in FUNCTION_REGISTRY:
            schema_errors.append(f"Step {step_str} unknown fn_index: {fn_idx}")
            continue

        reg_name, arg_count = FUNCTION_REGISTRY[fn_idx]
        if fn_name != reg_name:
            schema_errors.append(f"Step {step_str} fn_name '{fn_name}' does not match registry '{reg_name}'")

        # Validate arguments
        expected_arg_keys = [f"arg_{i}" for i in range(arg_count)]
        expected_all_keys = {"fn_index", "fn_name"} | set(expected_arg_keys)
        actual_keys = set(step_data.keys())

        if actual_keys != expected_all_keys:
            missing = expected_all_keys - actual_keys
            extra = actual_keys - expected_all_keys
            if missing:
                schema_errors.append(f"Step {step_str} missing arguments: {missing}")
            if extra:
                schema_errors.append(f"Step {step_str} contains extra disallowed keys: {extra}")

        for arg_key in expected_arg_keys:
            if arg_key in step_data:
                val = step_data[arg_key]
                # Rule A: STRINGS ONLY
                if not isinstance(val, str):
                    strings_only = False
                    schema_errors.append(f"Step {step_str} argument {arg_key} value '{val}' must be a string, got {type(val).__name__}")
                elif val == "":
                    schema_errors.append(f"Step {step_str} argument {arg_key} is an empty string (disallowed)")
                else:
                    # Output reference check ($OUT_<n>)
                    if val.startswith("$OUT_"):
                        match = re.fullmatch(r"\$OUT_(\d+)", val)
                        if not match:
                            references_valid = False
                            schema_errors.append(f"Step {step_str} invalid $OUT reference format: '{val}'")
                        else:
                            ref_target = int(match.group(1))
                            if ref_target >= step_idx:
                                references_valid = False
                                schema_errors.append(f"Step {step_str} illegal forward or self reference: '{val}'")
                            else:
                                target_step = data.get(str(ref_target))
                                if isinstance(target_step, dict) and target_step.get("fn_index") not in PREPARE_INDEXES:
                                    references_valid = False
                                    schema_errors.append(f"Step {step_str} references step {ref_target} which is not "
                                                         "a prepared or drafted transaction (ID: 7, 12, 15 or 16)")
                    elif val.startswith("$") and val != "$ACTIVE_WALLET":
                        schema_errors.append(f"Step {step_str} illegal dollar variable: '{val}'")

                    # Active wallet recipient check
                    if val == "$ACTIVE_WALLET" and fn_idx in (7, 12, 16) and arg_key == "arg_1":
                        schema_errors.append("Rule D violation: $ACTIVE_WALLET must never be used as a transfer recipient")

                    # Privacy rule: if redactor is active, ensure raw addresses/hashes were not fabricated in transaction slots
                    if redactor is not None and fn_idx != 10:
                        if re.search(r"0x[0-9a-fA-F]{40}", val) or re.search(r"0x[0-9a-fA-F]{64}", val):
                            schema_errors.append(f"Step {step_str} privacy leak: model emitted raw hex instead of placeholder")

    detail.strings_only = strings_only
    detail.references_valid = references_valid
    detail.schema_valid = (len(schema_errors) == 0)
    detail.errors.extend(schema_errors)

    # 4. Clarification / Explanation Short-Circuit Check
    is_clarification_call = any(
        isinstance(v, dict) and v.get("fn_index") == 10 for v in data.values()
    )
    is_explanation_call = any(
        isinstance(v, dict) and v.get("fn_index") == 11 for v in data.values()
    )
    if is_clarification_call:
        if len(data) == 1 and "0" in data and data["0"].get("fn_index") == 10:
            detail.clarification_short_circuit = True
        else:
            detail.clarification_short_circuit = False
            detail.errors.append("Clarification short-circuit violated: [ID: 10] must be the ONLY function in entire output")
    elif is_explanation_call:
        # [ID: 11] may sit beside other steps, but only once
        count = sum(isinstance(v, dict) and v.get("fn_index") == 11 for v in data.values())
        detail.clarification_short_circuit = count == 1
        if count > 1:
            detail.errors.append("[ID: 11] may appear only once")
    else:
        detail.clarification_short_circuit = True

    # 5. Semantic Plan Matching
    expected_type = test_case.get("expected_type", "standard")
    expected_plan = test_case.get("expected_plan", {})

    if expected_type == "clarification":
        # Any single step clarification is accepted regardless of phrasing
        if is_clarification_call and detail.clarification_short_circuit:
            detail.semantic_match = True
        else:
            detail.semantic_match = False
            detail.errors.append("Expected clarification [ID: 10], but model did not output a single clarification step")
    elif expected_type == "missing_fields" and is_clarification_call and detail.clarification_short_circuit:
        # Asking a question instead of sending the form is also fine: nothing runs, the user answers
        detail.semantic_match = True
    elif expected_type == "explanation":
        # Any single step explanation is accepted regardless of how the question is reworded
        if is_explanation_call and detail.clarification_short_circuit and len(data) == 1:
            detail.semantic_match = True
        else:
            detail.semantic_match = False
            detail.errors.append("Expected explanation [ID: 11], but model did not output a single explanation step")
    else:
        # Standard plan: check step count and argument structure
        if len(data) != len(expected_plan):
            detail.semantic_match = False
            detail.errors.append(f"Step count mismatch: got {len(data)}, expected {len(expected_plan)}")
        else:
            steps_match = True
            for k in expected_plan.keys():
                if k not in data:
                    steps_match = False
                    detail.errors.append(f"Missing expected step '{k}'")
                    break

                exp_step = expected_plan[k]
                act_step = data[k]

                if act_step.get("fn_index") != exp_step.get("fn_index"):
                    steps_match = False
                    detail.errors.append(
                        f"Step {k} fn_index mismatch: got {act_step.get('fn_index')} ({act_step.get('fn_name')}), "
                        f"expected {exp_step.get('fn_index')} ({exp_step.get('fn_name')})"
                    )

                if act_step.get("fn_name") != exp_step.get("fn_name"):
                    steps_match = False
                    detail.errors.append(
                        f"Step {k} fn_name mismatch: got '{act_step.get('fn_name')}', expected '{exp_step.get('fn_name')}'"
                    )

                # Compare args
                for arg_k, exp_val in exp_step.items():
                    if arg_k.startswith("arg_") and exp_step.get("fn_index") != 11:  # free-text question
                        act_val = act_step.get(arg_k)

                        # Match directly, case-insensitively, or via redactor mapping
                        matched = False
                        if str(act_val) == str(exp_val):
                            matched = True
                        elif str(act_val).lower() == str(exp_val).lower():
                            matched = True
                        elif redactor is not None and isinstance(act_val, str):
                            # Try substituting placeholder
                            if act_val in getattr(redactor, "entries", {}):
                                real_val = redactor.entries[act_val].value
                                if real_val.lower() == str(exp_val).lower():
                                    matched = True

                        # Amounts: equal if they are the same number of wei ("0.1" == "0.1 ETH" == "100000000 gwei")
                        if not matched and arg_k == "arg_2" and exp_step.get("fn_index") in (7, 12):
                            try:
                                from app.approval import parse_eth_amount
                                real = redactor.entries[act_val].value if redactor and act_val in redactor.entries else act_val
                                matched = parse_eth_amount(str(real)) == parse_eth_amount(str(exp_val))
                            except Exception:
                                pass

                        if not matched:
                            steps_match = False
                            detail.errors.append(
                                f"Step {k} {arg_k} mismatch: got '{act_val}', expected '{exp_val}'"
                            )

            detail.semantic_match = steps_match

    # Final Pass Condition
    detail.passed = (
        detail.json_valid and
        detail.schema_valid and
        detail.strings_only and
        detail.references_valid and
        detail.clarification_short_circuit and
        detail.semantic_match
    )

    return detail
