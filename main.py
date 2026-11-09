from approval_layer.approval import ApprovalManager, PreparedTransaction
from approval_layer.parser import ProposedTx, parse_transactions, process_txs

class Signer:
    def __init__(self):
        pass

    def sign_transaction(self, tx: PreparedTransaction):
        return (tx.transaction, True)

def main():
    
    try:
        approval_manager = ApprovalManager()

        signer = Signer()

        txs = parse_transactions(llm_json)

        if txs is None:
            return {"status" : "INVALID_JSON"}
        
        outputs = process_txs(txs, handlers)

        prepared_txs = [
            output for output in outputs
            if isinstance(output, PreparedTransaction)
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
            signer.sign_transaction(tx)
            for tx in prepared_txs
        ]

        return {"status" : "SIGNED", "signed_transactions": signed_txs}
    
    except Exception as e:
        return {"status" : "ERROR", "message" : str(e)}

def get_eth_balance():
    pass

def get_erc20_balance(s: str):
    pass

if __name__ == '__main__':

    llm_json = """
    {
        "0": {
            "fn_index": 0,
            "fn_name": "get_eth_balance"
        },
        "1": {
            "fn_index": 1,
            "fn_name": "get_erc20_balance",
            "arg_0": "Hi"
        }
    }
    """

    handlers = {
        0: get_eth_balance,
        1: get_erc20_balance,
    #     2: resolve_ens,
    #     3: estimate_gas_and_simulate,
    #     4: prepare_eth_transfer,
    #     5: prepare_erc20_transfer,
    #     6: prepare_erc20_approve,
    #     7: store_local_private_note,
    #     8: explain_action,
    #     9: request_clarification
    }
    print(main())
