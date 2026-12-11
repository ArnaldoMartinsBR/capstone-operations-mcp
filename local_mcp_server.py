"""
local_mcp_server.py - Local FastMCP server for the Operations Assistant.

Tools
  lookup_work_order(work_order_id)  details of one work order
  get_operations_kpis()             summary of operational performance

Transports
  python local_mcp_server.py                               STDIO (used by main.py)
  python local_mcp_server.py --transport http --port 8000  Streamable HTTP

The data in data/work_orders.json is SIMULATED training data. The file is read on
every call, so an edit is visible at once. Over STDIO, stdout carries the MCP
protocol, so this file never prints: log messages go to stderr.
"""

import argparse
import json
import logging
import os
import re
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

logging.basicConfig(level=logging.WARNING, format="[server] %(levelname)s %(message)s")
log = logging.getLogger("ops-server")

DATA_FILE = Path(os.getenv("WORK_ORDERS_FILE")
                 or Path(__file__).resolve().parent / "data" / "work_orders.json")
DATA_LABEL = "SIMULATED training data (local MCP server)"
ID_PATTERN = re.compile(r"WO\d{3,6}")


# --- Data model: what a valid record and a valid tool answer look like ------
class WorkOrder(BaseModel):
    """One record of the JSON file. A record that breaks these rules is not used."""
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1)
    priority: Literal["Low", "Medium", "High", "Critical"]
    status: Literal["Pending", "In Progress", "Completed"]
    assigned_team: str = Field(min_length=1)
    resolution_time_hours: float | None = Field(default=None, ge=0)


class LookupResult(BaseModel):
    """Output of lookup_work_order. FastMCP validates every answer against it."""
    result: Literal["found", "not_found", "invalid_input", "invalid_record"]
    work_order_id: str
    message: str
    work_order: WorkOrder | None = None
    data_source: str = DATA_LABEL


class KpiResult(BaseModel):
    """Output of get_operations_kpis."""
    total_work_orders: int = Field(ge=0)
    completed_work_orders: int = Field(ge=0)
    in_progress_work_orders: int = Field(ge=0)
    pending_work_orders: int = Field(ge=0)
    open_high_priority_ids: list[str]
    completion_rate_percent: float | None = Field(ge=0, le=100)
    average_resolution_time_hours: float | None = Field(ge=0)
    invalid_records_skipped: list[str]
    data_source: str = DATA_LABEL

    @model_validator(mode="after")
    def counts_add_up(self):
        parts = self.completed_work_orders + self.in_progress_work_orders + self.pending_work_orders
        if parts != self.total_work_orders:
            raise ValueError("status counts do not add up to the total")
        return self


# --- Loading ----------------------------------------------------------------
def load_work_orders() -> tuple[dict[str, WorkOrder], dict[str, str]]:
    """Return (valid records, {bad record id: reason})."""
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ToolError(f"Data file not found: {DATA_FILE.name}")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ToolError(f"Data file {DATA_FILE.name} is not valid JSON: {exc}")
    if not isinstance(raw, dict):
        raise ToolError(f"Data file {DATA_FILE.name} must be an object of work orders")

    good: dict[str, WorkOrder] = {}
    bad: dict[str, str] = {}
    for key, record in raw.items():
        order_id = key.strip().upper()
        if not ID_PATTERN.fullmatch(order_id):
            bad[key] = "the ID does not follow the WO + digits format"
            continue
        try:
            good[order_id] = WorkOrder.model_validate(record)
        except ValidationError as exc:
            bad[order_id] = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'record'}: {e['msg']}" for e in exc.errors())
    for order_id, reason in bad.items():
        log.warning("Invalid record %s skipped (%s)", order_id, reason)
    return good, bad


# --- Tools ------------------------------------------------------------------
def create_server(port: int = 8000) -> FastMCP:
    server = FastMCP("Local Operations Tools", host="127.0.0.1", port=port, log_level="WARNING")

    @server.tool()
    def lookup_work_order(
        work_order_id: Annotated[str, Field(description="Work order ID, for example WO101", max_length=50)],
    ) -> LookupResult:
        """Retrieve the details of ONE work order: description, priority, status, team, resolution time."""
        order_id = work_order_id.strip().upper()
        if not ID_PATTERN.fullmatch(order_id):
            return LookupResult(
                result="invalid_input", work_order_id=order_id,
                message="Invalid ID. Use WO followed by 3 to 6 digits, for example WO101.")
        good, bad = load_work_orders()
        if order_id in good:
            return LookupResult(result="found", work_order_id=order_id,
                                message="Work order found.", work_order=good[order_id])
        if order_id in bad:
            return LookupResult(result="invalid_record", work_order_id=order_id,
                                message=f"The record exists but is invalid: {bad[order_id]}")
        return LookupResult(result="not_found", work_order_id=order_id,
                            message=f"No work order named {order_id} exists in the data.")

    @server.tool()
    def get_operations_kpis() -> KpiResult:
        """Summarize operational performance: total, completed, in progress and pending work orders,
        open high-priority IDs, completion rate and average resolution time."""
        good, bad = load_work_orders()
        status = [o.status for o in good.values()]
        times = [o.resolution_time_hours for o in good.values() if o.resolution_time_hours is not None]
        return KpiResult(
            total_work_orders=len(good),
            completed_work_orders=status.count("Completed"),
            in_progress_work_orders=status.count("In Progress"),
            pending_work_orders=status.count("Pending"),
            open_high_priority_ids=[k for k, o in good.items()
                                    if o.priority in ("High", "Critical") and o.status != "Completed"],
            completion_rate_percent=round(100 * status.count("Completed") / len(good), 1) if good else None,
            average_resolution_time_hours=round(sum(times) / len(times), 2) if times else None,
            invalid_records_skipped=sorted(bad),
        )

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Local Operations MCP server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    create_server(args.port).run(transport="stdio" if args.transport == "stdio" else "streamable-http")
