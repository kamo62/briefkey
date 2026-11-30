"""Local stdio MCP tools for a single Briefkey project environment."""

import asyncio
import json
import os
import re

from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from client_api import Broker, BrokerError, workspace_path

ITEM_PATTERN = r"^sku-[a-z0-9-]{1,32}$"

server = Server("Briefkey")

REQUEST_INPUT = {
    "type": "object",
    "properties": {"request_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
    "required": ["request_id"],
    "additionalProperties": False,
}
TOOLS = [
    Tool(
        name="request_catalogue_check",
        description="Request permission for one sandbox catalogue check.",
        inputSchema={
            "type": "object",
            "properties": {"item": {"type": "string", "pattern": ITEM_PATTERN}},
            "additionalProperties": False,
        },
    ),
    Tool(
        name="catalogue_check_status",
        description="Check the approval or execution state without running the operation.",
        inputSchema=REQUEST_INPUT,
    ),
    Tool(
        name="run_catalogue_check",
        description="Execute an approved sandbox catalogue check once.",
        inputSchema=REQUEST_INPUT,
    ),
]


def scope():
    return workspace_path(os.environ["BRIEFKEY_PROJECT"], os.getenv("BRIEFKEY_ENVIRONMENT", "dev"))


def broker():
    return Broker(os.environ["BRIEFKEY_AGENT_TOKEN"])


@server.list_tools()
async def available_tools():
    try:
        capabilities = await asyncio.to_thread(broker().call, "GET", scope() + "/agent-capabilities")
    except BrokerError:
        return []
    return TOOLS if capabilities["catalogue_check"] else []


@server.call_tool()
async def invoke_tool(name, arguments):
    body = None
    if name == "request_catalogue_check":
        method = "POST"
        path = scope() + "/requests"
        body = arguments
    else:
        request_id = arguments.get("request_id", "")
        if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
            raise ValueError("Invalid Briefkey request ID")
        path = scope() + "/requests/" + request_id
        if name == "catalogue_check_status":
            method = "GET"
        elif name == "run_catalogue_check":
            method = "POST"
            path += "/execute"
        else:
            raise ValueError("Unknown Briefkey tool")
    result = await asyncio.to_thread(broker().call, method, path, body)
    return [TextContent(type="text", text=json.dumps(result))]


async def main():
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
