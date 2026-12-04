"""registry.py is the single source of truth: prompt, schema and handlers must agree with it."""

from app.agent import SYSTEM_PROMPT
from app.interface import EthInterface
from app.registry import REGISTRY, Kind, bind_handlers, output_json_schema


def test_prompt_lists_every_function_from_registry():
    assert "{{FUNCTION_REGISTRY}}" not in SYSTEM_PROMPT
    for spec in REGISTRY:
        assert f"[ID: {spec.index}] {spec.name} | Args: {len(spec.args)}" in SYSTEM_PROMPT


def test_indices_are_contiguous_and_clarification_is_unique():
    assert [s.index for s in REGISTRY] == list(range(len(REGISTRY)))
    assert [s.name for s in REGISTRY if s.kind is Kind.CLARIFY] == ["request_clarification"]


def test_every_handler_exists_on_interface():
    handlers = bind_handlers(EthInterface(w3=None))
    assert set(handlers) == {s.index for s in REGISTRY if s.kind not in (Kind.CLARIFY, Kind.EXPLAIN)}


def test_interface_cannot_sign():
    assert not any("sign" in name or "send" in name for name in dir(EthInterface) if not name.startswith("_"))


def test_schema_shape():
    schema = output_json_schema(4)
    assert schema["required"] == ["0"] and set(schema["properties"]) == {"0", "1", "2", "3"}
    variants = schema["properties"]["0"]["anyOf"]
    assert len(variants) == len(REGISTRY)
    for spec, variant in zip(REGISTRY, variants):
        assert variant["properties"]["fn_index"]["enum"] == [spec.index]
        assert set(variant["required"]) == {"fn_index", "fn_name", *spec.arg_keys}
        assert variant["additionalProperties"] is False
