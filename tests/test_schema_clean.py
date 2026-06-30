"""Tests for MCP inputSchema cleaning (P1-7)."""

import pytest

from microagent.mcp import clean_input_schema, MCPClient


class TestCleanInputSchema:
    def test_strips_additional_properties(self):
        schema = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "additionalProperties": False,
        }
        result = clean_input_schema(schema)
        assert "additionalProperties" not in result
        assert "properties" in result

    def test_strips_dollar_schema(self):
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {},
        }
        result = clean_input_schema(schema)
        assert "$schema" not in result
        assert "type" in result

    def test_preserves_valid_keys(self):
        schema = {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 100},
                "age": {"type": "integer", "minimum": 0, "maximum": 150},
            },
            "required": ["name"],
        }
        result = clean_input_schema(schema)
        assert result == schema  # nothing stripped

    def test_recursive_properties(self):
        schema = {
            "type": "object",
            "properties": {
                "nested": {
                    "type": "object",
                    "properties": {"x": {"type": "number"}},
                    "additionalProperties": True,
                },
            },
        }
        result = clean_input_schema(schema)
        assert "additionalProperties" not in result["properties"]["nested"]
        assert result["properties"]["nested"]["properties"]["x"]["type"] == "number"

    def test_recursive_items(self):
        schema = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "additionalProperties": False,
            },
        }
        result = clean_input_schema(schema)
        assert "additionalProperties" not in result["items"]

    def test_recursive_anyof(self):
        schema = {
            "anyOf": [
                {"type": "string", "additionalProperties": False},
                {"type": "number"},
            ],
        }
        result = clean_input_schema(schema)
        assert "additionalProperties" not in result["anyOf"][0]

    def test_strips_all_unsupported(self):
        schema = {
            "$schema": "...",
            "$id": "...",
            "$comment": "...",
            "type": "object",
            "additionalProperties": True,
            "patternProperties": {},
            "contains": {},
            "if": {},
            "then": {},
            "else": {},
            "properties": {"x": {"type": "string"}},
        }
        result = clean_input_schema(schema)
        for key in ("$schema", "$id", "$comment", "additionalProperties",
                     "patternProperties", "contains", "if", "then", "else"):
            assert key not in result

    def test_depth_limit(self):
        """Deep nesting doesn't crash."""
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        for _ in range(15):
            schema = {"type": "object", "properties": {"nested": schema}}
        result = clean_input_schema(schema)
        assert "type" in result

    def test_empty_schema(self):
        assert clean_input_schema({}) == {}

    def test_enum_preserved(self):
        schema = {"type": "string", "enum": ["a", "b", "c"]}
        assert clean_input_schema(schema) == schema

    def test_default_preserved(self):
        schema = {"type": "string", "default": "hello"}
        assert clean_input_schema(schema) == schema


class TestSchemaCleaningInGetToolSchemas:
    def test_schemas_are_cleaned(self):
        """get_tool_schemas should return cleaned schemas."""
        client = MCPClient("test", "echo")
        client.tools = [{
            "name": "my_tool",
            "description": "A tool",
            "inputSchema": {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "additionalProperties": False,
            },
        }]
        client.handlers = {"mcp__test__my_tool": lambda **kw: "ok"}

        schemas = client.get_tool_schemas()
        assert len(schemas) == 1
        params = schemas[0]["function"]["parameters"]
        assert "$schema" not in params
        assert "additionalProperties" not in params
        assert params["properties"]["x"]["type"] == "string"
