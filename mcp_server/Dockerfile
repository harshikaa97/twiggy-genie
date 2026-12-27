FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/mcp_server
COPY mcp_server/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY mcp_server/ .

RUN python -c "import httpx, mcp, pydantic, pydantic_settings, starlette, uvicorn; import app.main"

ENV MCP_HOST=0.0.0.0 \
    MCP_PORT=8001
EXPOSE 8001
CMD ["python", "-m", "app.main"]
