import os
import requests
import json
import time

MODEL_NAME = "gemma4:e4b"
URL = "http://localhost:11434/api/chat"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def read_file_to_string(file_path: str) -> str:
    resolved_path = os.path.join(BASE_DIR, file_path) if not os.path.isabs(file_path) else file_path
    with open(resolved_path, 'r', encoding='utf-8') as file:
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
    from tests.evaluator import evaluate_output

    cases_path = os.path.join(BASE_DIR, "tests", "test_cases.json")
    with open(cases_path, "r", encoding="utf-8") as f:
        all_cases = json.load(f)

    # Select representative test cases across key capabilities
    SAMPLE_TEST_IDS = ["TC-01", "TC-07", "TC-11", "TC-14", "TC-19", "TC-29", "TC-37", "TC-48"]
    sample_cases = [c for c in all_cases if c["id"] in SAMPLE_TEST_IDS]

    print("========== SYSTEM PROMPT BENCHMARK (SAMPLE SUITE) ==========\n")
    print(f"Model: {MODEL_NAME} | Cases: {len(sample_cases)}\n")
    total_score = 0

    for i, test in enumerate(sample_cases):
        print(f"--- Test {i+1}: [{test['id']}] {test['name']} ---")
        print(f"User Prompt: '{test['prompt']}'")

        session_id = f"test_session_{test['id']}"

        start_time = time.time()
        raw_output = model(query=test["prompt"], session_key=session_id)
        exec_time = time.time() - start_time

        if not raw_output:
            print("FATAL: Model returned None (API Error).")
            continue

        detail = evaluate_output(raw_output, test)

        if detail.passed:
            print(f"  [PASS] Output matches schema and semantics (Time: {exec_time:.2f}s)")
            total_score += 1
        else:
            print(f"  [FAIL] Output validation failed (Time: {exec_time:.2f}s)")
            for err in detail.errors:
                print(f"    - Error: {err}")
            print(f"\nExpected:\n{json.dumps(test.get('expected_plan'), indent=2)}")
            print(f"\nActual Output:\n{raw_output}")

        print("-" * 60 + "\n")

    print(f"========== FINAL SCORE: {total_score}/{len(sample_cases)} ==========")
    print("Tip: Run `python3 tests/run_benchmark.py` to evaluate the full 70-test suite.")
