"""The reply format for small local models.

The server turns this schema into a grammar, so a reply always parses. It names the plan before the
actions, because actions start to play while the rest of the reply is still being written. The
replies are the ones `reply.py` reads. Coordinates run from 0 to GRID, which is what Holo and other
Qwen based models are trained to give.
"""

from typing import Any

GRID = 1000
PROMPT = "prompt_compact.md"

TEXT = {"type": "string", "minLength": 1}
IDENTIFIER = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,15}$"}
PLACE = {"type": "integer", "minimum": 0, "maximum": GRID}


def record(**fields: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def tool(name: str, **fields: Any) -> dict[str, Any]:
    return {"id": IDENTIFIER, "tool": {"const": name}, **fields}


TOOLS = (
    tool(
        "click",
        x=PLACE,
        y=PLACE,
        button={"enum": ["left", "right"]},
        count={"type": "integer", "minimum": 1, "maximum": 3},
    ),
    tool("pointer", instruction=TEXT),
    tool("type", text=TEXT),
    tool("press_key", keys={"type": "array", "items": TEXT, "minItems": 1, "maxItems": 4}),
    tool("scroll", x=PLACE, y=PLACE, notches={"type": "integer", "minimum": -50, "maximum": 50}),
    tool("drag", x=PLACE, y=PLACE, to_x=PLACE, to_y=PLACE),
    tool("move", x=PLACE, y=PLACE),
    tool("switch", title=TEXT),
    tool("wait", seconds={"type": "integer", "minimum": 1, "maximum": 10}),
)
ACTIONS = {
    "type": "array",
    "minItems": 1,
    "maxItems": 12,
    "items": {
        "anyOf": [
            *(record(**fields, plan_item_id=IDENTIFIER) for fields in TOOLS),
            record(
                **tool("confirm", question=TEXT, action={"anyOf": [record(**f) for f in TOOLS]}),
                plan_item_id=IDENTIFIER,
            ),
        ]
    },
}
PLAN = {
    "type": "array",
    "minItems": 1,
    "maxItems": 8,
    "items": record(
        id=IDENTIFIER,
        instruction_ids={
            "type": "array",
            "minItems": 1,
            "maxItems": 8,
            "items": {"type": "integer", "minimum": 1, "maximum": 999},
        },
        item=TEXT,
        done={"type": "boolean"},
    ),
}
IDS = {"type": "array", "items": IDENTIFIER, "maxItems": 12}


def reply(kind: str, **fields: Any) -> dict[str, Any]:
    return record(kind={"const": kind}, **fields)


COMPACT_SCHEMA = {
    "anyOf": [
        reply("submit", plan=PLAN, actions=ACTIONS),
        reply("edit", plan=PLAN, set={**ACTIONS, "minItems": 0}, remove=IDS),
        reply("continue"),
        reply("assistant"),
        reply("stop_batch"),
        reply("ask", text=TEXT, choices={"type": "array", "items": TEXT, "maxItems": 4}),
        reply("finish", plan=PLAN, text=TEXT),
        reply("finish", text=TEXT),
    ]
}
COMPACT_FORMAT = {
    "format": {"type": "json_schema", "name": "reply", "strict": True, "schema": COMPACT_SCHEMA}
}
