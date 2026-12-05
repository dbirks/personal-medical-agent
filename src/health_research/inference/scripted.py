from __future__ import annotations

import json
from typing import Any
from uuid import uuid4


def tool_call(name: str, args: dict, call_id: str | None = None) -> dict:
    return {
        "id": call_id or f"call_{uuid4().hex}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def tool_calls(*calls: dict) -> dict:
    return {"role": "assistant", "content": None, "tool_calls": list(calls)}


def text(content: str) -> dict:
    return {"role": "assistant", "content": content}


def final_output(tool_name: str, args: dict[str, Any]) -> dict:
    return tool_calls(tool_call(tool_name, args))
