"""Tests for the local MCP server. No OpenAI key, no internet: python test_local_server.py"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from mcp.client.streamable_http import streamablehttp_client

SERVER = str(Path(__file__).resolve().parent / "local_mcp_server.py")
failures = 0

# The tests use their own data, so the README exercises on data/work_orders.json do not break them.
ORDER = {"description": "Test", "priority": "Low", "status": "Pending",
         "assigned_team": "T", "resolution_time_hours": None}
FIXTURE = {
    "WO101": {**ORDER, "priority": "High"},
    "WO102": {**ORDER, "status": "Completed", "resolution_time_hours": 4.5},
    "WO103": {**ORDER, "priority": "High", "status": "In Progress"},
    "WO104": {**ORDER, "status": "Completed", "resolution_time_hours": 2.0},
    "WO105": ORDER,
}


def check(name, condition, detail=""):
    global failures
    failures += not condition
    print(f"  {'PASS' if condition else 'FAIL'}  {name}" + (f"  ({detail})" if not condition else ""))


async def call(session, tool, **arguments):
    return await session.call_tool(tool, arguments)


async def normal_checks(session):
    await session.initialize()
    tools = {t.name: t for t in (await session.list_tools()).tools}
    check("2 tools discovered", set(tools) == {"lookup_work_order", "get_operations_kpis"}, str(list(tools)))
    check("both declare an output schema", all(t.outputSchema for t in tools.values()))

    r = (await call(session, "lookup_work_order", work_order_id=" wo101 ")).structuredContent
    check("existing ID, normalized", r["result"] == "found" and r["work_order_id"] == "WO101", str(r))
    check("result names its data source", "SIMULATED" in r["data_source"])
    r = (await call(session, "lookup_work_order", work_order_id="WO999")).structuredContent
    check("unknown ID -> not_found", r["result"] == "not_found", str(r))
    for value in ("", "banana", "WO101; DROP TABLE"):
        r = (await call(session, "lookup_work_order", work_order_id=value)).structuredContent
        check(f"bad ID {value!r} -> invalid_input", r["result"] == "invalid_input", str(r))
    check("missing argument -> tool error", (await call(session, "lookup_work_order")).isError)
    check("wrong type -> tool error", (await call(session, "lookup_work_order", work_order_id=["WO101"])).isError)

    k = (await call(session, "get_operations_kpis")).structuredContent
    check("KPIs: 5 total = 2 completed + 1 in progress + 2 pending",
          (k["total_work_orders"], k["completed_work_orders"], k["in_progress_work_orders"],
           k["pending_work_orders"]) == (5, 2, 1, 2), str(k))
    check("KPIs: 40% complete, average 3.25 h",
          (k["completion_rate_percent"], k["average_resolution_time_hours"]) == (40.0, 3.25), str(k))
    check("KPIs: open high priority = WO101, WO103", k["open_high_priority_ids"] == ["WO101", "WO103"])


def stdio(data_file):
    env = {**get_default_environment(), "WORK_ORDERS_FILE": str(data_file)}
    return stdio_client(StdioServerParameters(command=sys.executable, args=[SERVER], env=env))


async def with_data(folder, text, checks):
    path = Path(folder) / "broken.json"
    path.unlink(missing_ok=True)
    if text is not None:
        path.write_text(text, encoding="utf-8")
    async with stdio(path) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        await checks(s)


async def bad_data_checks(folder):
    async def one_bad(s):
        k = (await call(s, "get_operations_kpis")).structuredContent
        check("one bad record: skipped and reported",
              k["invalid_records_skipped"] == ["WO102"] and k["total_work_orders"] == 4, str(k))
        r = (await call(s, "lookup_work_order", work_order_id="WO102")).structuredContent
        check("lookup of the bad record -> invalid_record", r["result"] == "invalid_record", str(r))

    async def is_error(s):
        r = await call(s, "get_operations_kpis")
        check("unusable file -> clean tool error", r.isError and "Data file" in r.content[0].text, str(r.content))

    async def empty(s):
        k = (await call(s, "get_operations_kpis")).structuredContent
        check("empty file: zero, no division error",
              k["total_work_orders"] == 0 and k["completion_rate_percent"] is None, str(k))

    bad = {**FIXTURE, "WO102": {**FIXTURE["WO102"], "status": "Banana"}}
    await with_data(folder, json.dumps(bad), one_bad)
    await with_data(folder, "{ not json", is_error)
    await with_data(folder, None, is_error)
    await with_data(folder, "{}", empty)


async def main():
    with tempfile.TemporaryDirectory() as folder:
        data = Path(folder) / "fixture.json"
        data.write_text(json.dumps(FIXTURE), encoding="utf-8")

        print("STDIO transport")
        async with stdio(data) as (r, w), ClientSession(r, w) as s:
            await normal_checks(s)

        print("HTTP transport")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen([sys.executable, SERVER, "--transport", "http", "--port", str(port)],
                                   env={**os.environ, "WORK_ORDERS_FILE": str(data)},
                                   stderr=subprocess.DEVNULL)
        try:
            for _ in range(60):
                try:
                    socket.create_connection(("127.0.0.1", port), 0.5).close()
                    break
                except OSError:
                    await asyncio.sleep(0.5)
            async with streamablehttp_client(f"http://127.0.0.1:{port}/mcp") as (r, w, _), ClientSession(r, w) as s:
                await normal_checks(s)
        finally:
            process.terminate()
            process.wait(10)

        print("Bad data (STDIO)")
        await bad_data_checks(folder)

    print("\nAll local server tests passed." if not failures else f"\n{failures} check(s) FAILED.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
