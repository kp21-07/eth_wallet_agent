import os

# Checks on the test cases themselves, without models: run with the backend in source/ (see
# tests/Makefile). Keep away from the real ~/.sawal/ data: everything in memory. Must be set
# before app.config is imported.
os.environ["POLICY_FILE"] = ""
os.environ["DATA_DB"] = ""
# The test client sends "Host: testserver"; the real app only answers to localhost / 127.0.0.1.
os.environ["ALLOWED_HOSTS"] = "localhost,127.0.0.1,testserver"
