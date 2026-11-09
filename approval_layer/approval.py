from dataclasses import dataclass

@dataclass(frozen=True)
class PreparedTransaction:
    transaction: tuple
    description: str
    network: str
    estimated_fee: str

class ApprovalManager:

    def display_transaction(self, prepared_tx: PreparedTransaction):
        print("""
        ╔═══════════════════════════════════════════════════════════════╗
        ║                      TRASACTION APPROVAL                      ║
        ╚═══════════════════════════════════════════════════════════════╝
        """)
        print(f"Description   : {prepared_tx.description}")
        print(f"Network       : {prepared_tx.network}")
        print(f"Estimated Fee : {prepared_tx.estimated_fee}")
        print(f"Transaction   : {prepared_tx.transaction}")
        print()
        print("<---------------------------|[ --- ]|--------------------------->")
    def request_approval(self, prepared_tx: PreparedTransaction) -> bool:
        self.display_transaction(prepared_tx)

        response = input(
            "Do you approve this transaction? (yes/no): "
        ).strip().lower()

        return response == "yes"
