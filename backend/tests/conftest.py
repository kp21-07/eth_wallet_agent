import os
import sys
from unittest.mock import MagicMock

# Keep tests away from the real ~/.efw/policy.json. Must be set before app.config is imported.
os.environ["POLICY_FILE"] = ""
# ...and away from the real ~/.efw/efw.db: persistence is off unless a test opens its own file.
os.environ["DATA_DB"] = ""
# ...and away from the real ~/.efw/contacts.db: the contact book is in memory.
os.environ["CONTACTS_DB"] = ""

try:
    import web3
except ModuleNotFoundError:
    mock_w3 = MagicMock()
    mock_w3.is_address.return_value = True
    mock_w3.to_checksum_address = lambda a: a.lower()
    mock_w3.HTTPProvider = MagicMock()
    sys.modules["web3"] = mock_w3
    exceptions_mock = MagicMock()
    exceptions_mock.TransactionNotFound = type("TransactionNotFound", (Exception,), {})
    sys.modules["web3.exceptions"] = exceptions_mock
    sys.modules["eth_account"] = MagicMock()
    sys.modules["eth_account.messages"] = MagicMock()
