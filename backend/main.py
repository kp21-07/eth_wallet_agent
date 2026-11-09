from web3 import Web3, HTTPProvider
from approval import ApprovalManager
from approval import parse_transactions, process_txs
from interface import EthInterface
from agent import model
from agent import read_file_to_string

def main(eth: EthInterface, llm_json: str, handlers: dict):
    
    try:
        approval_manager = ApprovalManager()

        txs = parse_transactions(llm_json)

        if txs is None:
            return {"status" : "INVALID_JSON"}
        
        outputs = process_txs(txs, handlers)

        prepared_txs = [
            output for output in outputs
            if isinstance(output, dict)
        ]

        # No transaction preparation required
        if not prepared_txs:
            return {
                "status": "COMPLETED",
                "outputs": outputs
            }

        # Gather approval requests
        approval_requests = []
        for prepared_tx in prepared_txs:
            approval_requests.append((prepared_tx, approval_manager.request_approval(prepared_tx)))

        #If any is to be rejected, do not approve at all
        if not all(approved for _, approved in approval_requests):
            for _, approved in approval_requests:
                if not approved:
                    return {"status" : "REJECTED"}
        
        # Sign the transactions
        signed_txs = [
            eth.sign_and_send_transaction(tx)
            for tx in prepared_txs
        ]

        return {"status" : "SIGNED", "signed_transactions": signed_txs}
    
    except Exception as e:
        return {"status" : "ERROR", "message" : str(e)}

if __name__ == '__main__':
    
    prompt = input("Enter Prompt for the Model:\n")
    llm_json = model(prompt, "0")

    if not llm_json:
        exit()

    w3 = Web3(HTTPProvider("http://127.0.0.1:8545"))
    eth = EthInterface(w3)

    handlers = {
        0: eth.read_balance_wei,
        1: eth.read_balance_eth,
        2: eth.read_gas_price_wei,
        3: eth.read_gas_price_gwei,
        4: eth.estimate_gas,
        5: eth.estimate_transaction_fee_wei,
        6: eth.estimate_transaction_fee_eth,
        7: eth.prepare_eth_transaction,
        8: eth.read_transaction_details,
        9: eth.read_transaction_status,
    }

    print(main(eth, llm_json, handlers))
