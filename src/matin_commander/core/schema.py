from __future__ import annotations

import inspect
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints


def _json_type(annotation: Any) -> dict:
    origin = get_origin(annotation)
    if origin in {Union, UnionType}:
        options = [item for item in get_args(annotation) if item is not type(None)]
        return _json_type(options[0]) if options else {}
    if origin is list:
        arguments = get_args(annotation)
        item_type = _json_type(arguments[0]) if arguments else {}
        return {"type": "array", "items": item_type}
    if origin is dict:
        return {"type": "object", "additionalProperties": True}
    mapping = {
        str: "string", int: "integer", float: "number", bool: "boolean",
    }
    value = mapping.get(annotation)
    return {"type": value} if value else {}


def tool_input_schema(function: Any) -> dict:
    signature = inspect.signature(function)
    try:
        hints = get_type_hints(function)
    except (NameError, TypeError):
        hints = {}
    properties: dict[str, dict] = {}
    required: list[str] = []
    for name, parameter in signature.parameters.items():
        if name == "self" or parameter.kind in {
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        }:
            continue
        schema = _json_type(hints.get(name, parameter.annotation))
        if parameter.default is not inspect.Parameter.empty:
            if isinstance(parameter.default, (str, int, float, bool)):
                schema["default"] = parameter.default
        else:
            required.append(name)
        properties[name] = schema
    result: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        result["required"] = required
    return result
