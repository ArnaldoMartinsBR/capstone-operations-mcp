# Capstone: End-to-End Operations MCP Assistant

Kyndryl Generative AI Training, Module II, Day 6. All work order data is simulated.

An **Operations Assistant** that answers questions in plain language by using tools from several **MCP servers**:

- **A local FastMCP server** (`local_mcp_server.py`) with two tools over `data/work_orders.json`.
- **Remote MCP servers** over HTTP: **DeepWiki** (public documentation of GitHub repositories, no token) and, optionally, the official **GitHub MCP server** (read-only, needs a token).
- **OpenTelemetry traces** of every question, printed in the terminal and sent to **Jaeger** when it is running.
- **An MCP client and agent loop** (`main.py`) that discovers the tools, offers them to the OpenAI Responses API as functions, runs the ones the model asks for, and prints one answer with an execution summary.

```
question -> main.py (MCP client + agent loop) <-> OpenAI Responses API
               |-- STDIO --> local_mcp_server.py   [LOCAL]
               |-- HTTP  --> DeepWiki              [DOCS]
               |-- HTTP  --> GitHub MCP (optional) [GITHUB]
```

## Files

| File | Purpose |
|---|---|
| `capstone_operations_mcp_EN_executed.ipynb` | **Read this first.** The whole project after a real run, with all outputs (nothing to install) |
| `capstone_operations_mcp_EN.ipynb` | The same notebook, clean, ready to run |
| `main.py` | The assistant: MCP client, agent loop, logs and summary |
| `local_mcp_server.py` | The local MCP server (STDIO or HTTP) |
| `test_local_server.py` | Automatic tests of the local server (no key, no internet) |
| `data/work_orders.json` | Course data: 5 simulated work orders |
| `requirements.txt` | Pinned packages |
| `.env.example` | Settings template. Copy to `.env` and add your key |

## How the requirements are met

| Requirement (`Problem Statement.docx`) | Where |
|---|---|
| FastMCP local server with `lookup_work_order` and `get_operations_kpis` | `local_mcp_server.py` |
| STDIO or HTTP transport | Both: `--transport stdio` (default) or `--transport http` |
| Validate inputs | ID format check plus the tool's input schema |
| Validate tool output | Pydantic models (`LookupResult`, `KpiResult`) checked by FastMCP and published as output schemas |
| Missing or invalid records handled gracefully | `not_found`, `invalid_input`, `invalid_record`; a bad record is skipped and listed; a damaged file gives a clean error |
| Returned data clearly identified | `data_source` in every result; `[LOCAL]`, `[DOCS]`, `[GITHUB]` labels |
| Configuration from `.env` | `main.py`, `.env.example` |
| Local **and** remote MCP servers, automatic discovery, conversion to OpenAI functions | `configure_servers`, `discover`, `Tool.as_openai` |
| Multi-step tool-calling workflow and final answer | `_agent_loop` (limit: 8 rounds) |
| Error handling, logging, monitoring, execution summaries | Log lines, OpenTelemetry traces, summary after each answer, `logs/runs.jsonl` |
| End-to-end, transparent demonstration | Notebook, sections 5 to 9 |

## Run it (Windows, PowerShell)

Python 3.10 or newer (run and tested with 3.13).

1. Open a terminal in this folder, then create and activate a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   If PowerShell blocks the script, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` and activate again.
2. Install the packages:
   ```powershell
   python -m pip install -r requirements.txt
   ```
3. Create `.env`, open it and replace `your_openai_api_key_here` with your key. Never commit `.env`.
   ```powershell
   Copy-Item .env.example .env
   ```
4. Run it, in any of these ways:
   ```powershell
   python test_local_server.py
   python main.py
   python main.py -q "Show the operational KPIs."
   ```
   Or open `capstone_operations_mcp_EN.ipynb`, choose the `.venv` kernel and run all cells.

Questions to try:

- `Show the operational KPIs.`
- `Look up work order WO101 and explain its current status.`
- `Check work order WO103, retrieve operational KPIs, and look for relevant GitHub issues in octocat/Hello-World.`
- `Check work order WO102 and, using the documentation of the modelcontextprotocol/python-sdk repository, explain how an MCP client connects to a server over STDIO.` (uses the local and the remote server in one answer)

**Jaeger (optional).** Start it **before** the assistant, with one of these, and open <http://localhost:16686> (service `operations-mcp-assistant`):

- Docker: `docker run --rm -p 16686:16686 -p 4318:4318 jaegertracing/jaeger:latest`
- No Docker: download Jaeger v2 for Windows from <https://www.jaegertracing.io/download/> and run `.\jaeger.exe` in another terminal.

Each question is one trace: `ask_assistant` at the top, with one `model round N` per model call and one `tool NAME [SOURCE]` per tool call. Without Jaeger, the same tree is still printed after each answer.

![A trace in Jaeger: two model rounds, one local tool and one remote tool](images/jaeger_trace.png)

**GitHub (optional).** Create a *fine-grained* token with **read-only** access to public repositories and put it in `GITHUB_TOKEN`. Without it, the assistant works and says that GitHub could not be consulted.

**MCP Inspector (optional, needs Node.js).** `npx @modelcontextprotocol/inspector .\.venv\Scripts\python.exe local_mcp_server.py`

## Design decisions

- **One task per server.** Each MCP connection lives in its own async task with a timeout, so one broken server cannot stop the others or the program.
- **Two remote servers.** GitHub is the one in the course guide but needs a token. DeepWiki needs none, so anyone can see the remote part working.
- **Allowed tools are filtered.** From GitHub, only names that start with `get_`, `list_` or `search_` and contain no write word; from DeepWiki, a fixed list.
- **Secrets stay in the client.** The local server starts with a minimal environment and never sees the API key or the token.
- **"In Progress" is counted.** The KPIs separate completed, in progress and pending, so the parts add up to the total.
- **Traces always on.** Spans go to memory, so the tree can be printed anywhere, and to Jaeger only when it is listening. They contain the question, the answer and the tool arguments and results, but no keys.
- **Grounding check in code.** Each work order ID in an answer must appear in a tool result; otherwise the summary shows a warning.

## Limits

- The grounding check covers work order IDs, not every sentence. Answers vary a little between runs.
- The executed notebook ran **without** a GitHub token, so it shows the GitHub server as unavailable. The GitHub connection was not tested.
- Questions that use DeepWiki send the search text to a public service. Do not type confidential data.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `OPENAI_API_KEY is missing` | Create `.env` (step 3) |
| `CERTIFICATE_VERIFY_FAILED` | Antivirus or proxy inspects HTTPS. `truststore` (in `requirements.txt`) solves it |
| `no answer after 30 s` on a remote server | Network, antivirus or proxy is blocking streaming. The other servers still work |
| `Jaeger: off` | Start Jaeger first, then run the assistant again |
| `No module named 'mcp.server.fastmcp'` | A newer `mcp` is active. Use this project's `.venv` |
