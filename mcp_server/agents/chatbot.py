"""
chatbot.py — interactive analytics agent (human-in-the-loop).

You type a question; the model decides which MCP tools to call, the script runs
them, and the model answers. This is the conversational counterpart to
daily_report.py, which runs the same MCP plumbing autonomously.

The tool-calling loop:
  1. Send the conversation + the MCP tool list to DeepSeek.
  2. If the reply asks for tool calls, run them via MCP and append the results.
  3. Repeat until the reply has no tool calls — that text is the answer.

Usage:
  python -m mcp_server.agents.chatbot
  python -m mcp_server.agents.chatbot --model deepseek-v4-pro
"""

import argparse
import asyncio
import json
import os

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.stdio import stdio_client

from mcp_server.agents._runtime import (
    assistant_turn,
    call_tool,
    make_client,
    mcp_tool_to_openai,
    server_params,
)

_DEFAULT_MODEL = "deepseek-v4-pro"


async def run(model: str) -> None:
    load_dotenv()
    client = make_client()

    # Launch the MCP server as a subprocess and open a session over stdio.
    async with stdio_client(server_params()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # Discover the tools the server offers and expose them to the model.
            tools = (await session.list_tools()).tools
            openai_tools = [mcp_tool_to_openai(t) for t in tools]

            print(f"Connected — {len(tools)} tools: {', '.join(t.name for t in tools)}")
            print(f"Model: {model}. Ask a question, or 'quit' to exit.\n")

            messages: list[dict] = []
            while True:
                try:
                    question = input("You: ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
                if question.lower() in ("quit", "exit", "q"):
                    break
                if not question:
                    continue

                messages.append({"role": "user", "content": question})

                # Tool-calling loop: keep going until the model stops asking for tools.
                while True:
                    msg = client.chat.completions.create(
                        model=model, messages=messages, tools=openai_tools,
                    ).choices[0].message
                    messages.append(assistant_turn(msg))

                    if not msg.tool_calls:
                        print(f"\nAgent: {msg.content}\n")
                        break

                    for tc in msg.tool_calls:
                        args = json.loads(tc.function.arguments)
                        print(f"  → {tc.function.name}({json.dumps(args, ensure_ascii=False)})")
                        result = await call_tool(session, tc.function.name, args)
                        messages.append({
                            "role": "tool", "tool_call_id": tc.id, "content": result,
                        })


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(description="FX Payments — interactive MCP chatbot")
    ap.add_argument("--model", default=os.environ.get("MODEL", _DEFAULT_MODEL),
                    help=f"Model to use (default: $MODEL or {_DEFAULT_MODEL})")
    asyncio.run(run(ap.parse_args().model))


if __name__ == "__main__":
    main()
