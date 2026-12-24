# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned definitions for the existing bounded model-callable tool registry.

This contract validates structure, not authority. Handlers retain their current
account/scope/revision checks; confirmed writes remain separate card protocols.
"""
import copy
import inspect
import json
import re

VERSION = 1
IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,99}\Z")


class Tool:
    """A read-only capability. handler(arguments) -> JSON-serialisable result."""

    def __init__(self, name, description, parameters, handler):
        self.name, self.description, self.parameters, self.handler = name, description, parameters, handler

    def spec(self):
        return {'name': self.name, 'description': self.description,
                'arguments': {k: v['description'] for k, v in self.parameters.items()}}

    def native_spec(self):
        """spec() plus the required argument names, so a gateway can offer a real schema."""
        required = [k for k, v in self.parameters.items() if v.get('required')]
        return {**self.spec(), **({'required': required} if required else {})}

    def validate(self, arguments):
        if type(arguments) is not dict or set(arguments) - set(self.parameters):
            raise ValueError('INVALID_ARGUMENTS')
        clean = {}
        for key, rule in self.parameters.items():
            value = arguments.get(key)
            if value is None:
                if rule.get('required'):
                    raise ValueError('MISSING_ARGUMENT:' + key)
                continue
            if type(value) is not str or not 0 < len(value) <= rule.get('max', 200):
                raise ValueError('INVALID_ARGUMENT:' + key)
            clean[key] = value
        return clean


def registry(tools):
    """Reject ambiguous/malformed definitions before model dispatch."""
    result = {}
    for tool in tools:
        if not isinstance(tool, Tool) or type(tool.name) is not str or not IDENTIFIER.fullmatch(tool.name):
            raise ValueError('INVALID_TOOL_DEFINITION')
        if tool.name in result:
            raise ValueError('DUPLICATE_TOOL:' + tool.name)
        if type(tool.description) is not str or not tool.description.strip() or not callable(tool.handler):
            raise ValueError('INVALID_TOOL_DEFINITION')
        if type(tool.parameters) is not dict:
            raise ValueError('INVALID_TOOL_SCHEMA')
        for key, rule in tool.parameters.items():
            if type(key) is not str or not IDENTIFIER.fullmatch(key) or type(rule) is not dict:
                raise ValueError('INVALID_TOOL_SCHEMA')
            if set(rule) - {'description', 'required', 'max'}:
                raise ValueError('INVALID_TOOL_SCHEMA')
            if type(rule.get('description')) is not str or not rule['description'].strip():
                raise ValueError('INVALID_TOOL_SCHEMA')
            if type(rule.get('required', False)) is not bool or type(rule.get('max', 200)) is not int or rule.get('max', 200) <= 0:
                raise ValueError('INVALID_TOOL_SCHEMA')
        result[tool.name] = tool
    return result


def manifest(tools):
    return {'version': VERSION, 'tools': [
        {'name': tool.name, 'description': tool.description, 'parameters': copy.deepcopy(tool.parameters)}
        for tool in registry(tools).values()]}


async def invoke(tool, clean):
    """Run once; validate the result before presenting a success receipt."""
    result = tool.handler(clean)
    if inspect.isawaitable(result):
        result = await result
    try:
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError('INVALID_TOOL_RESULT') from None
    return result
