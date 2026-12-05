"""Choosing the network on the settings page (app/networks.py, runtime_config "network"): a fixed
list (anvil, sepolia), each switch checked against the node's chain id and refused while anything
is in flight; the node URL, which may carry a provider's API key, never shown beyond its host;
daily limits counted per network; Sepolia waits longer for a block."""

import json

import pytest
from fastapi.testclient import TestClient

from app import llm, server
from app.audit import AuditLog
from app.config import Config
from app.db import Database
from app.networks import CHAINS, safe_url
from app.proposals import ProposalStore
from app.runtime_config import DEFAULTS, FIELDS, RuntimeConfig
from tests.offline.test_server import TXH, _authorised, chain_returns, client, unsigned_tx  # noqa: F401

KEY = "s3cr3tApiKey0123456789"
SEPOLIA = f"https://sepolia.example-provider.io/v3/{KEY}"  # your own provider, set in SEPOLIA_RPC_URL


@pytest.fixture(autouse=True)
def keyed_sepolia():
    """SEPOLIA_RPC_URL with an API key in it; afterwards every setting, the node and the
    connection go back to the defaults (settings write onto the global Config)."""
    old = DEFAULTS.sepolia_rpc_url
    object.__setattr__(DEFAULTS, "sepolia_rpc_url", SEPOLIA)
    yield
    object.__setattr__(DEFAULTS, "sepolia_rpc_url", old)
    for name in FIELDS:
        object.__setattr__(Config, name, getattr(DEFAULTS, name))
    object.__setattr__(Config, "rpc_url", DEFAULTS.rpc_url)
    server._connect()


@pytest.fixture
def api(tmp_path, monkeypatch):
    """The settings API with fake nodes: url -> the chain id it reports (None = not answering)."""
    rc = RuntimeConfig(Database(str(tmp_path / "sawal.db")), may_sign=lambda a: True)
    nodes = {DEFAULTS.rpc_url: 31337, SEPOLIA: 11155111}
    monkeypatch.setattr(server, "runtime_config", rc)
    monkeypatch.setattr(server, "audit_log", AuditLog())
    monkeypatch.setattr(server, "store", ProposalStore())
    monkeypatch.setattr(server, "_node_chain_id", lambda url: nodes.get(url))
    monkeypatch.setattr(llm, "installed_models", lambda timeout=5: ["gemma4:e4b"])
    return TestClient(server.app), rc, nodes


def switch(client, network):
    return client.put("/api/config", json={"values": {"network": network}})


def everything_shown(client) -> str:
    """Everything the page and the logs could show about the node."""
    return json.dumps([client.get("/api/config").json(), client.get("/api/privacy").json(),
                       server.audit_log.entries()])


# ── the list ────────────────────────────────────────────────────────────────

def test_only_anvil_and_sepolia_can_be_chosen(api):
    client, _, _ = api
    body = client.get("/api/config").json()
    assert [c["value"] for c in body["fields"]["network"]["choices"]] == ["anvil", "sepolia"]
    assert {k: v["chain_id"] for k, v in body["networks"].items()} == {"anvil": 31337, "sepolia": 11155111}
    assert "mainnet" in body["network_not_supported"]
    for unsupported in ("mainnet", "ethereum", "holesky", SEPOLIA):
        assert switch(client, unsupported).status_code == 400
    assert Config.network == "anvil"


def test_an_unsupported_network_in_the_environment_falls_back_to_anvil(tmp_path):
    old = DEFAULTS.network
    object.__setattr__(DEFAULTS, "network", "mainnet")
    try:
        RuntimeConfig(Database(str(tmp_path / "sawal.db")), may_sign=lambda a: True)
        assert Config.network == "anvil" and Config.rpc_url == DEFAULTS.rpc_url
    finally:
        object.__setattr__(DEFAULTS, "network", old)


# ── switching ───────────────────────────────────────────────────────────────

def test_switching_connects_to_the_new_node_and_survives_a_restart(api, tmp_path):
    client, rc, _ = api
    r = switch(client, "sepolia")
    assert r.status_code == 200 and r.json()["values"]["network"] == "sepolia"
    assert Config.rpc_url == SEPOLIA and server.w3.provider.endpoint_uri == SEPOLIA
    assert "network anvil → sepolia" in server.audit_log.entries()[-1]["text"]
    RuntimeConfig(rc.db, may_sign=lambda a: True)                      # a restart reads the choice back
    assert Config.network == "sepolia" and Config.rpc_url == SEPOLIA


def test_a_node_on_another_chain_is_refused(api):
    client, _, nodes = api
    nodes[SEPOLIA] = 1                                                   # e.g. a mainnet URL by mistake
    r = switch(client, "sepolia")
    assert r.status_code == 400 and "on chain 1, not Sepolia" in r.json()["detail"]
    assert Config.network == "anvil" and Config.rpc_url == DEFAULTS.rpc_url


def test_a_node_that_does_not_answer_is_refused(api):
    client, _, nodes = api
    nodes[SEPOLIA] = None
    r = switch(client, "sepolia")
    assert r.status_code == 503 and "can't reach the Sepolia" in r.json()["detail"]
    nodes[DEFAULTS.rpc_url], nodes[SEPOLIA] = None, 11155111
    switch(client, "sepolia")
    r = switch(client, "anvil")                                          # anvil not running
    assert r.status_code == 503 and "make -C source run-anvil" in r.json()["detail"]


def test_no_switch_while_a_payment_or_a_request_is_in_flight(api, monkeypatch):
    client, _, _ = api
    p = server.store.add(session_id="s1", tx=unsigned_tx(), model_args={}, recipient_source="user",
                         tainted=False, warning=None, checks=[], message={})
    server.store.set_status(p, "authorised")                             # with the wallet
    r = switch(client, "sepolia")
    assert r.status_code == 409 and "waiting for your wallet" in r.json()["detail"]
    server.store.set_status(p, "confirmed")
    monkeypatch.setitem(server.chats_in_use, "s1", 1)                    # a chat still answering
    assert switch(client, "sepolia").status_code == 409
    assert Config.network == "anvil"


def test_reset_goes_back_to_anvil_and_reconnects(api):
    client, _, _ = api
    switch(client, "sepolia")
    assert client.post("/api/config/reset").status_code == 200
    assert Config.network == "anvil" and server.w3.provider.endpoint_uri == DEFAULTS.rpc_url


# ── the API key ─────────────────────────────────────────────────────────────

def test_the_api_key_is_never_shown_only_the_host(api):
    client, _, nodes = api
    switch(client, "sepolia")
    shown = everything_shown(client)
    assert KEY not in shown and "sepolia.example-provider.io" in shown
    assert client.get("/api/config").json()["read_only"]["rpc_url"] == "https://sepolia.example-provider.io"
    nodes[SEPOLIA] = 1
    switch(client, "anvil")
    assert KEY not in switch(client, "sepolia").json()["detail"]         # not in error messages either


def test_safe_url_keeps_scheme_host_and_port_only():
    assert safe_url("https://user:pass@node.example.io:8545/v3/key?x=1") == "https://node.example.io:8545"
    assert safe_url("http://[::1]:8545") == "http://[::1]:8545"
    assert safe_url("not a url") == "(invalid URL)"


# ── limits and waiting, per network ─────────────────────────────────────────

def test_the_daily_limit_counts_each_network_separately():
    store = ProposalStore()
    for chain in (31337, 31337, 11155111):
        p = store.add(session_id="s1", tx={**unsigned_tx(), "chainId": chain}, model_args={},
                      recipient_source="user", tainted=False, warning=None, checks=[], message={})
        store.begin_authorise(p.id)
    assert store.spent_since(0, chain_id=31337) == 2 * 10**17
    assert store.spent_since(0, chain_id=11155111) == 10**17
    assert store.spent_since(0) == 3 * 10**17                            # all networks, when asked


def test_sepolia_waits_at_least_three_minutes_for_a_block(client, monkeypatch):  # noqa: F811
    pid = _authorised(client, monkeypatch)
    chain_returns(monkeypatch)
    waited = []
    real = server.w3.eth.wait_for_transaction_receipt
    server.w3.eth.wait_for_transaction_receipt = lambda h, timeout=None, poll_latency=None: (
        waited.append(timeout) or real(h, timeout, poll_latency))
    object.__setattr__(Config, "network", "sepolia")                     # put back by keyed_sepolia()
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    assert waited == [max(Config.receipt_timeout, CHAINS["sepolia"].min_receipt_wait)] == [180]
