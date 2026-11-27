import os

# Keep tests away from the real ~/.efw/policy.json. Must be set before app.config is imported.
os.environ["POLICY_FILE"] = ""
# ...and away from the real ~/.efw/efw.db (chats, proposals, audit log, contacts): all in memory.
os.environ["DATA_DB"] = ""
