"""Not run by pytest. Starts the server exactly as Claude and ChatGPT would, from the config files the installer wrote."""
import asyncio
import json
import sys
import tomllib

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from busy_ledger_mcp import wizard


async def talk(name, e):
    # The apps pass on only a few basic variables, so start with a minimal environment too.
    async with stdio_client(StdioServerParameters(command=e["command"], args=e["args"], env=e["env"])) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = (await s.list_tools()).tools
            res = await s.call_tool("company_overview", {})
            text = res.content[0].text
            print(f"{name}: {len(tools)} tools, overview: {text[:160]}")
            if res.is_error or "COMP0001" not in text:
                sys.exit(1)

for f in wizard.claude_files():
    asyncio.run(talk(f"Claude ({f})", json.loads(f.read_text(encoding="utf-8"))["mcpServers"]["busy"]))
asyncio.run(talk("ChatGPT", tomllib.loads(wizard.chatgpt_file().read_text(encoding="utf-8"))["mcp_servers"]["busy"]))
