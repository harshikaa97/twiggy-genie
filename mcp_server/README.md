# Twiggy Genie MCP server (D2.1)

Standalone MCP service built with the official Python MCP SDK. It exposes a
stateless Streamable HTTP endpoint at `/mcp` and an unauthenticated `GET /health`
endpoint. It does not connect to PostgreSQL, does not call the Commerce API yet
and does not implement authentication yet.

## Configuration

Copy `.env.example` to `.env` in `mcp_server` (never commit `.env`). Environment
variables override the file.

| Variable | Default | Notes |
| --- | --- | --- |
| `MCP_HOST` | `127.0.0.1` | Bind host |
| `MCP_PORT` | `8001` | Bind port, 1-65535 |
| `COMMERCE_API_BASE_URL` | `http://localhost:8000` | Base URL for D2.2+ Commerce API calls |
| `COMMERCE_API_TIMEOUT_SECONDS` | `10` | Positive finite number |
| `APP_ENV` | `development` | Environment label |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |

## Windows PowerShell: install

Run from the repository root:

```powershell
Set-Location mcp_server
if (!(Test-Path .env)) { Copy-Item .env.example .env }
..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

## Windows PowerShell: start

From the `mcp_server` directory:

```powershell
..\.venv\Scripts\python.exe -m app.main
```

The command uses `MCP_HOST` and `MCP_PORT`. Alternatively, run Uvicorn directly:

```powershell
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Check the health endpoint from a second PowerShell terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health
```

The MCP endpoint is `http://127.0.0.1:8001/mcp` (Streamable HTTP, stateless).

## Windows PowerShell: test and lint

From the `mcp_server` directory:

```powershell
..\.venv\Scripts\python.exe -m pytest
..\.venv\Scripts\ruff.exe check .
..\.venv\Scripts\ruff.exe format --check .
```

Tests use an in-process ASGI transport and do not need a database, a running
Commerce API or a network port.

## Docker

Build from the repository root:

```powershell
docker build -f mcp_server/Dockerfile -t twiggy-genie-mcp .
docker run --rm -p 8001:8001 twiggy-genie-mcp
```

The image sets `MCP_HOST=0.0.0.0` and `MCP_PORT=8001` and exposes port 8001.
