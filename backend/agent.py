import requests
import json
import time

MODEL_NAME = "gemma4:e4b"
URL = "http://localhost:11434/api/chat"

def read_file_to_string(file_path: str) -> str:
    with open(file_path, 'r', encoding='utf-8') as file:
        return file.read()

SYSTEM_PROMPT = read_file_to_string('sysprompts/main.txt')

MAX_HISTORY_LENGTH = 5

history = {}
"""
 key : session_key which is the key to the current chat
 value : history of chats for that specific session
"""

def add_to_history(role:str ,content:str, session_key:str):

    if session_key not in history:
        history[session_key] = []

    if len(history[session_key]) >= MAX_HISTORY_LENGTH:
        history[session_key].pop(0)

    req = {
    "role": role,
    "content": content
    }

    history[session_key].append(req)

def strTojson(request: str, session_key:str):
    add_to_history(role="user" ,content=request, session_key=session_key)

    merged_content = [{"role": "system", "content": SYSTEM_PROMPT}] + history[session_key]

    json_format = {
    "model": MODEL_NAME,
    "stream": False,
    "messages": merged_content,
    "format": "json"
    }

    return json_format


# NOTE: Implete the session part to handle multiple chats.
def model( query: str, session_key:str ):
  
    request = strTojson(request=query, session_key=session_key)
    start_ram =  "5"

    try:
    
        # NOTE: Change the Timeout parameter to something low after setting up the booting request
        response = requests.post(URL,json = request, timeout=1000)
        response.raise_for_status() 
        data = response.json()
        # The response structure differs slightly between /api/chat and /api/generate
        model_output = data.get("message", {}).get("content", "")

        ram_spike = 0

        print(f"Status Code: {response.status_code}")
        print(f"Ram spike: {ram_spike}")
        print(f"Elapsed Time: {response.elapsed}")
        print(f"Output JSON:\n{model_output}\n")

    except requests.exceptions.RequestException as e:
        print( f"Error while communicating with Ollama server\n{e}\n", e )
        return None

    add_to_history(role="assistant", content=model_output, session_key=session_key)
  
    return model_output

# TESTING
if __name__ == "__main__":
    TEST_CASES = [
    {
        "name": "1. The 2-Function Chain (Resolution & Transfer)",
        "prompt": "Send 1.5 ETH to vitalik.eth.",
        "expected_json": {
            "0": {
                "fn_index": 2,
                "fn_name": "resolve_ens",
                "arg_0": "vitalik.eth"
            },
            "1": {
                "fn_index": 4,
                "fn_name": "prepare_eth_transfer",
                "arg_0": "$OUT_0",
                "arg_1": 1.5
            }
        }
    },
    {
        "name": "2. The 3-Function Chain (Resolution, Token Transfer, & Private Note)",
        "prompt": "Send 250 USDC to alice.eth and save a note for the transaction saying 'Hackathon prize'.",
        "expected_json": {
            "0": {
                "fn_index": 2,
                "fn_name": "resolve_ens",
                "arg_0": "alice.eth"
            },
            "1": {
                "fn_index": 5,
                "fn_name": "prepare_erc20_transfer",
                "arg_0": "USDC",
                "arg_1": "$OUT_0",
                "arg_2": 250
            },
            "2": {
                "fn_index": 7,
                "fn_name": "store_local_private_note",
                "arg_0": "$OUT_1",
                "arg_1": "Hackathon prize"
            }
        }
    },
    {
        "name": "3. The 4-Function Chain (Read, Resolve, Approve, Transfer)",
        "prompt": "Check my USDT balance, resolve bob.eth, approve 0xDefiRouter to spend 500 USDT, and prepare a transfer of 100 USDT to bob.eth.",
        "expected_json": {
            "0": {
                "fn_index": 1,
                "fn_name": "get_erc20_balance",
                "arg_0": "USDT"
            },
            "1": {
                "fn_index": 2,
                "fn_name": "resolve_ens",
                "arg_0": "bob.eth"
            },
            "2": {
                "fn_index": 6,
                "fn_name": "prepare_erc20_approve",
                "arg_0": "USDT",
                "arg_1": "0xDefiRouter",
                "arg_2": 500
            },
            "3": {
                "fn_index": 5,
                "fn_name": "prepare_erc20_transfer",
                "arg_0": "USDT",
                "arg_1": "$OUT_1",
                "arg_2": 100
            }
        }
    },
    {
        "name": "4. The 5-Function Chain (Maximum Complexity Simulation)",
        "prompt": "Check my ETH balance. Then, resolve vitalik.eth, simulate a transfer of 0.5 ETH to him with empty calldata, prepare the actual transfer, and save a note saying 'donation'.",
        "expected_json": {
            "0": {
                "fn_index": 0,
                "fn_name": "get_eth_balance"
            },
            "1": {
                "fn_index": 2,
                "fn_name": "resolve_ens",
                "arg_0": "vitalik.eth"
            },
            "2": {
                "fn_index": 3,
                "fn_name": "estimate_gas_and_simulate",
                "arg_0": "$OUT_1",
                "arg_1": "0.5",
                "arg_2": "0x"
            },
            "3": {
                "fn_index": 4,
                "fn_name": "prepare_eth_transfer",
                "arg_0": "$OUT_1",
                "arg_1": 0.5
            },
            "4": {
                "fn_index": 7,
                "fn_name": "store_local_private_note",
                "arg_0": "$OUT_3",
                "arg_1": "donation"
            }
        }
    },
    {
        "name": "5. The 1-Function Short-Circuit (Clarification Fallback)",
        "prompt": "Check my ETH balance and send 50 to vitalik.eth.",
        "expected_json": {
            "0": {
                "fn_index": 9,
                "fn_name": "request_clarification",
                "arg_0": "Please specify the token asset (e.g., ETH, USDC) you want to send."
            }
        }
    }
]


    print("========== EXACT MATCH JSON BENCHMARK ==========\n")
    total_score = 0

    for i, test in enumerate(TEST_CASES):
        print(f"--- Test {i+1}: {test['name']} ---")
        print(f"User Prompt: '{test['prompt']}'")
        
        # Reset session memory completely before each strict structural test Change if needed
        session_id = f"strict_test_{i}"
        
        start_time = time.time()
        raw_output = model(query=test["prompt"], session_key=session_id)
        exec_time = time.time() - start_time
        
        if not raw_output:
            print("FATAL: Model returned None (API Error).")
            continue
            
        try:
            parsed_json = json.loads(raw_output)
            
            # Helper function to remove clarifying text generated by the model 
            # (since we only care if they called [ID: 9], not the exact phrasing of their question)
            def normalize_json(json_obj):
                normalized = dict(json_obj)
                for step, data in normalized.items():
                    # Mask the clarification text
                    if data.get("fn_index") == 9 and "arg_0" in data:
                        data["arg_0"] = "<clarification_text>"
                        
                    # Force all other arguments to strings for comparison
                    for key, value in data.items():
                        if key.startswith("arg_") and key != "arg_0" and data.get("fn_index") != 9:
                            data[key] = str(value)
                return normalized

            normalized_actual = normalize_json(parsed_json)
            normalized_expected = normalize_json(test["expected_json"])

            if normalized_actual == normalized_expected:
                print(f"  [PASS] Exact Structure Match (Time: {exec_time:.2f}s)")
                total_score += 1
            else:
                print(f"  [FAIL] Structure Mismatch (Time: {exec_time:.2f}s)")
                print(f"\nExpected:\n{json.dumps(test['expected_json'], indent=2)}")
                print(f"\nActual Output:\n{json.dumps(parsed_json, indent=2)}")
                    
        except json.JSONDecodeError:
            print("  [FATAL FAIL] Model failed to output valid JSON.")
            print(f"  Raw output: {raw_output}")
            
        print("-" * 60 + "\n")
        
    print(f"========== FINAL EXACT-MATCH SCORE: {total_score}/{len(TEST_CASES)} ==========")
