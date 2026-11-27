import os

# Keep tests away from the real ~/.efw/policy.json. Must be set before app.config is imported.
os.environ["POLICY_FILE"] = ""
# ...and away from the real ~/.efw/efw.db: persistence is off unless a test opens its own file.
os.environ["DATA_DB"] = ""
