"""A tiny MCP client for PlayCast: shows the *client* side of the protocol.

It launches the PlayCast server as a subprocess, talks to it over stdio using the
MCP Python SDK, and lets you list/call tools, read resources and render prompts.

Examples:
    playcast-client tools
    playcast-client resources
    playcast-client read sports://rules/pickleball
    playcast-client score surfing "Santa Cruz"
    playcast-client score running "Sunnyvale, CA" --when "tomorrow 7am"
    playcast-client best cycling "Sunnyvale, CA" --days 5
    playcast-client call compare '{"sports": ["tennis", "pickleball"], "locations": ["Sunnyvale, CA"]}'
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def server_params() -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-m", "playcast.server"])


def _print_result(result) -> None:
    if getattr(result, "is_error", False):
        print("Error:", " ".join(getattr(c, "text", "") for c in result.content))
        return
    if getattr(result, "structured_content", None):
        data = result.structured_content
        print(json.dumps(data.get("result", data), indent=2))
        return
    for c in result.content:
        print(getattr(c, "text", c))


async def run(args: argparse.Namespace) -> None:
    async with stdio_client(server_params()) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()

            if args.cmd == "info":
                print(f"Connected to {init.server_info.name} {init.server_info.version}")
                print(init.instructions or "")
            elif args.cmd == "tools":
                for t in (await session.list_tools()).tools:
                    first_line = (t.description or "").strip().splitlines()[0]
                    print(f"- {t.name}: {first_line}")
            elif args.cmd == "resources":
                for r in (await session.list_resources()).resources:
                    print(f"- {r.uri}: {r.description or r.name}")
                for r in (await session.list_resource_templates()).resource_templates:
                    print(f"- {r.uri_template}: {r.description or r.name}")
            elif args.cmd == "prompts":
                for p in (await session.list_prompts()).prompts:
                    params = ", ".join(a.name for a in (p.arguments or []))
                    print(f"- {p.name}({params}): {p.description}")
            elif args.cmd == "read":
                res = await session.read_resource(args.uri)
                for c in res.contents:
                    print(getattr(c, "text", c))
            elif args.cmd == "prompt":
                kv = dict(a.split("=", 1) for a in args.kv)
                res = await session.get_prompt(args.name, kv)
                for m in res.messages:
                    print(f"[{m.role}] {getattr(m.content, 'text', m.content)}")
            elif args.cmd == "call":
                _print_result(await session.call_tool(args.tool, json.loads(args.json_args or "{}")))
            elif args.cmd == "score":
                _print_result(await session.call_tool(
                    "score_sport", {"sport": args.sport, "location": args.location, "when": args.when}))
            elif args.cmd == "best":
                _print_result(await session.call_tool(
                    "best_time_window", {"sport": args.sport, "location": args.location,
                                         "days": args.days, "duration_hours": args.hours}))


def main() -> None:
    p = argparse.ArgumentParser(prog="playcast-client", description="Command-line MCP client for PlayCast")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="connect and show server info")
    sub.add_parser("tools", help="list tools")
    sub.add_parser("resources", help="list resources and resource templates")
    sub.add_parser("prompts", help="list prompts")
    r = sub.add_parser("read", help="read a resource, e.g. sports://rules/surfing")
    r.add_argument("uri")
    pr = sub.add_parser("prompt", help="render a prompt, e.g. prompt should_i_go sport=surfing location='Santa Cruz'")
    pr.add_argument("name")
    pr.add_argument("kv", nargs="*")
    c = sub.add_parser("call", help="call any tool with JSON arguments")
    c.add_argument("tool")
    c.add_argument("json_args", nargs="?")
    s = sub.add_parser("score", help="score a sport at a place")
    s.add_argument("sport")
    s.add_argument("location")
    s.add_argument("--when", default=None)
    b = sub.add_parser("best", help="best time windows for a sport")
    b.add_argument("sport")
    b.add_argument("location")
    b.add_argument("--days", type=int, default=3)
    b.add_argument("--hours", type=int, default=2)
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
