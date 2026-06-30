"""
daily_report.py — autonomous daily insights agent.

Same MCP plumbing as chatbot.py, but with no human in the loop: it investigates
the data on its own and writes the three most important insights of the day to
reports/YYYY-MM-DD.md, framed for a busy manager.

The loop is identical to the chatbot's tool-calling loop — the only differences
are that the "question" is a fixed system brief and the output is saved, not
printed turn by turn.

Usage:
  python -m mcp_server.agents.daily_report           # save to reports/
  python -m mcp_server.agents.daily_report --print   # print instead of saving
"""

import argparse
import asyncio
import json
import os
from datetime import date
from pathlib import Path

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

_DEFAULT_MODEL     = "deepseek-v4-pro"
_DEFAULT_MAX_TOOLS = 12

SYSTEM_PROMPT = """\
You are a finance business analyst for a cross-border B2B FX payments platform.
Today is {today}. You advise a manager who has two minutes — be concrete and brief.

Your evidence is three read-only tools over the analytics warehouse:
  get_transaction_metrics(start_date, end_date) — volume, fees, settled/failed rates.
  get_transactions_by(group_by, start_date, end_date) — the same split by
        'payment_method', 'currency_code', 'direction' or 'status'.
  get_partner_billing(month) — monthly fees and commission per partner.
Dates are 'YYYY-MM-DD', month is 'YYYY-MM'. The business earns from payment volume
and loses customers to failures; watch volume, failure rate, and partner billing.

Find the THREE most important insights for today. For each one, compare a recent
window to the prior equivalent period (e.g. last 7 days vs the 7 before) so the
finding is about CHANGE, not just current state. Use a few tool calls per insight.

Write ONLY Markdown for the manager — no preamble, no code fences, no SQL. Keep the
numbers that prove each point in a small table. Use this exact shape:

# Daily Insights — {today}

## 1. <short, plain-English headline>
**What's happening:** one or two sentences with the key numbers.
**Why it matters:** the business impact in one sentence.
**Recommendation:** the single action the manager should take.

| metric | recent | prior | change |
|---|---|---|---|
| ... | ... | ... | ... |

## 2. <headline>
(same shape)

## 3. <headline>
(same shape)
"""


async def run(model: str, print_only: bool, force: bool, max_tool_calls: int) -> None:
    load_dotenv()
    client = make_client()
    reports_dir = Path(__file__).resolve().parents[2] / "reports"

    async with stdio_client(server_params()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            openai_tools = [mcp_tool_to_openai(t) for t in tools]
            print(f"Agent started — {len(tools)} tools. Model: {model}.")

            messages: list[dict] = [
                {"role": "system", "content": SYSTEM_PROMPT.format(today=date.today().isoformat())},
                {"role": "user",   "content": "Produce today's three insights now."},
            ]

            report, calls = "", 0
            while True:
                # Stop offering tools once the budget is spent, forcing a final answer.
                kwargs: dict = {"model": model, "messages": messages, "tools": openai_tools}
                if calls >= max_tool_calls:
                    kwargs["tool_choice"] = "none"

                msg = client.chat.completions.create(**kwargs).choices[0].message
                messages.append(assistant_turn(msg))

                if not msg.tool_calls:
                    report = msg.content or ""
                    break

                for tc in msg.tool_calls:
                    args = json.loads(tc.function.arguments)
                    calls += 1
                    print(f"  → {tc.function.name}({json.dumps(args, ensure_ascii=False)})  [{calls}/{max_tool_calls}]")
                    result = await call_tool(session, tc.function.name, args)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

    if print_only:
        print("\n" + report)
        return

    reports_dir.mkdir(exist_ok=True)
    path = reports_dir / f"{date.today().isoformat()}.md"
    if path.exists() and not force:
        print(f"Report already exists: {path} (use --force to overwrite).")
        return
    path.write_text(report, encoding="utf-8")
    print(f"Report saved → {path}")


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(description="Autonomous daily insights report.")
    ap.add_argument("--model", default=os.environ.get("MODEL", _DEFAULT_MODEL),
                    help=f"Model to use (default: $MODEL or {_DEFAULT_MODEL})")
    ap.add_argument("--max-tool-calls", type=int, default=_DEFAULT_MAX_TOOLS,
                    dest="max_tool_calls", help="tool-call budget before the final answer")
    ap.add_argument("--print", action="store_true", dest="print_only",
                    help="print to stdout instead of saving")
    ap.add_argument("--force", action="store_true", help="overwrite today's report")
    args = ap.parse_args()
    asyncio.run(run(args.model, args.print_only, args.force, args.max_tool_calls))


if __name__ == "__main__":
    main()
