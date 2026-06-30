"""
_runtime.py — shared MCP + DeepSeek plumbing for both agents.

chatbot.py (interactive) and daily_report.py (autonomous) connect to the same
MCP server over stdio and drive the same tool-calling loop. The boilerplate they
share lives here so each agent file shows only its own behaviour.
"""

import os
import sys

from mcp import StdioServerParameters
from openai import OpenAI

# DeepSeek's API is OpenAI-compatible; only the base URL differs.
DEEPSEEK_BASE_URL = "https://api.deepseek.com"


def make_client() -> OpenAI:
    """Return a DeepSeek client, exiting with a clear message if the key is unset."""
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        print("Error: DEEPSEEK_API_KEY is not set (add it to .env).", file=sys.stderr)
        sys.exit(1)
    return OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)


def server_params() -> StdioServerParameters:
    """Parameters to launch mcp_server.server as a stdio subprocess."""
    return StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server"])


def mcp_tool_to_openai(tool) -> dict:
    """Convert an MCP Tool into the OpenAI/DeepSeek function-tool schema."""
    return {
        "type": "function",
        "function": {
            "name":        tool.name,
            "description": tool.description or "",
            "parameters":  tool.inputSchema,
        },
    }


async def call_tool(session, name: str, arguments: dict) -> str:
    """Call an MCP tool and return its text output as a single string."""
    result = await session.call_tool(name, arguments)
    if result.isError:
        return f"[tool error] {result.content}"
    parts = [c.text for c in result.content if hasattr(c, "text")]
    return "\n".join(parts) if parts else "(no data)"


def assistant_turn(msg) -> dict:
    """Mirror an assistant response back into history, carrying any tool_calls."""
    entry: dict = {"role": "assistant", "content": msg.content}
    if msg.tool_calls:
        entry["tool_calls"] = [
            {
                "id":       tc.id,
                "type":     "function",
                "function": {"name": tc.function.name, "arguments": tc.function.arguments},
            }
            for tc in msg.tool_calls
        ]
    return entry
