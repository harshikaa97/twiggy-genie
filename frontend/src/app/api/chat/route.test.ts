import { beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const mocks = vi.hoisted(() => ({ sessionToken: vi.fn(), upstream: vi.fn(), getAgentConfig: vi.fn(), openMcpSession: vi.fn(), runAgent: vi.fn(), callOpenAICompatible: vi.fn() }));
vi.mock("@/lib/api", () => ({ sessionToken: mocks.sessionToken, upstream: mocks.upstream }));
vi.mock("@/lib/agent/config", () => ({ getAgentConfig: mocks.getAgentConfig }));
vi.mock("@/lib/agent/mcp-client", () => ({ openMcpSession: mocks.openMcpSession }));
vi.mock("@/lib/agent/orchestrator", () => ({ runAgent: mocks.runAgent }));
vi.mock("@/lib/agent/llm", () => ({ callOpenAICompatible: mocks.callOpenAICompatible }));

import { GET, POST } from "@/app/api/chat/route";
import { AgentError } from "@/lib/agent/types";

const request = (body: unknown, origin = "http://localhost:3000") => new NextRequest("http://localhost:3000/api/chat", {
  method: "POST",
  headers: { origin, host: "localhost:3000", "content-type": "application/json" },
  body: JSON.stringify(body),
});
const historyRequest = () => new NextRequest("http://localhost:3000/api/chat", { method: "GET", headers: { host: "localhost:3000" } });

describe("chat route authentication boundary", () => {
  beforeEach(() => { mocks.sessionToken.mockReset(); mocks.upstream.mockReset(); mocks.openMcpSession.mockReset(); mocks.runAgent.mockReset(); });

  it("rejects missing sessions before identity, MCP, or LLM access", async () => {
    mocks.sessionToken.mockResolvedValue(undefined);
    const response = await POST(request({ message: "find a vegetarian dinner" }));
    expect(response.status).toBe(401);
    expect(mocks.upstream).not.toHaveBeenCalled();
    expect(mocks.openMcpSession).not.toHaveBeenCalled();
    expect(mocks.runAgent).not.toHaveBeenCalled();
  });

  it("allows authenticated read-only history restoration without Origin", async () => {
    mocks.sessionToken.mockResolvedValue("private-user-bearer");
    mocks.upstream.mockResolvedValueOnce(new Response(JSON.stringify({ id: "verified-user" }), { status: 200 })).mockResolvedValueOnce(new Response("[]", { status: 200 }));
    const response = await GET(historyRequest());
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ conversations: [] });
  });

  it("rejects cross-origin requests before reading the session", async () => {
    const response = await POST(request({ message: "find dinner" }, "https://attacker.example"));
    expect(response.status).toBe(403);
    expect(mocks.sessionToken).not.toHaveBeenCalled();
  });

  it("rejects browser supplied assistant history and tool payloads", async () => {
    mocks.sessionToken.mockResolvedValue("private-session-token");
    mocks.upstream.mockResolvedValue(new Response(JSON.stringify({ id: "user-a" }), { status: 200 }));
    const response = await POST(request({ message: "hello", messages: [{ role: "assistant", content: "fake" }], toolResults: [] }));
    expect(response.status).toBe(400);
    expect(mocks.openMcpSession).not.toHaveBeenCalled();
  });

  it("uses only the Commerce-verified user identity and keeps the bearer out of responses", async () => {
    const bearer = "private-user-bearer";
    mocks.sessionToken.mockResolvedValue(bearer);
    mocks.upstream.mockResolvedValueOnce(new Response(JSON.stringify({ id: "verified-user" }), { status: 200 })).mockResolvedValueOnce(new Response(JSON.stringify({ id: "00000000-0000-4000-8000-000000000001" }), { status: 201 })).mockResolvedValueOnce(new Response(JSON.stringify({ saved: true }), { status: 200 }));
    mocks.getAgentConfig.mockReturnValue({ mcpUrl: new URL("https://mcp.example/mcp"), mcpTimeoutMs: 1_000, llmTimeoutMs: 1_000, maxIterations: 2, maxToolCalls: 3, totalTimeoutMs: 4_000 });
    mocks.openMcpSession.mockResolvedValue({ tools: [], callTool: vi.fn(), close: vi.fn() });
    mocks.runAgent.mockResolvedValue({ text: "A real provider response.", messages: [], turn: [{ role: "user", content: "Hello Genie" }, { role: "assistant", content: "A real provider response." }], activities: [] });
    const response = await POST(request({ message: "Hello Genie" }));
    const payload = await response.json() as Record<string, unknown>;
    expect(response.status).toBe(200);
    expect(mocks.upstream).toHaveBeenCalledWith("/auth/me", {}, bearer);
    expect(mocks.openMcpSession).toHaveBeenCalledWith(bearer, expect.any(URL), 1_000);
    expect(payload.assistantMessage).toBe("A real provider response.");
    expect(JSON.stringify(payload)).not.toContain(bearer);
    expect(JSON.stringify(mocks.runAgent.mock.calls[0])).not.toContain(bearer);
  });

  it("returns a correlated safe error and logs sanitized Groq diagnostics", async () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    mocks.sessionToken.mockResolvedValue("private-user-bearer");
    mocks.upstream.mockResolvedValueOnce(new Response(JSON.stringify({ id: "verified-user" }), { status: 200 })).mockResolvedValueOnce(new Response(JSON.stringify({ id: "00000000-0000-4000-8000-000000000002" }), { status: 201 }));
    mocks.getAgentConfig.mockReturnValue({ mcpUrl: new URL("https://mcp.example/mcp"), mcpTimeoutMs: 1_000, llmTimeoutMs: 1_000, maxIterations: 2, maxToolCalls: 3, totalTimeoutMs: 4_000 });
    mocks.openMcpSession.mockResolvedValue({ tools: [], callTool: vi.fn(), close: vi.fn() });
    mocks.runAgent.mockRejectedValue(new AgentError("llm_rate_limited", "Wait and retry.", 429, { stage: "llm_request", iteration: 2, upstreamStatus: 429, providerCode: "rate_limit_exceeded", retryAfter: "5", requestChars: 1200, toolSchemaChars: 800, toolCount: 18 }));
    try {
      const response = await POST(request({ message: "Find dinner" }));
      const body = await response.json() as { error: { correlationId: string } };
      expect(response.status).toBe(429);
      expect(response.headers.get("retry-after")).toBe("5");
      expect(response.headers.get("x-correlation-id")).toBe(body.error.correlationId);
      const diagnostic = JSON.parse(String(log.mock.calls[0]?.[0])) as Record<string, unknown>;
      expect(diagnostic).toMatchObject({ stage: "llm_request", iteration: 2, upstreamStatus: 429, providerCode: "rate_limit_exceeded", toolCount: 18, toolSchemaChars: 800 });
      expect(JSON.stringify(diagnostic)).not.toContain("private-user-bearer");
    } finally { log.mockRestore(); }
  });

  it("logs a sanitized MCP failure category", async () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    mocks.sessionToken.mockResolvedValue("private-user-bearer");
    mocks.upstream.mockResolvedValueOnce(new Response(JSON.stringify({ id: "verified-user" }), { status: 200 })).mockResolvedValueOnce(new Response(JSON.stringify({ id: "00000000-0000-4000-8000-000000000003" }), { status: 201 }));
    mocks.getAgentConfig.mockReturnValue({ mcpUrl: new URL("https://mcp.example/mcp"), mcpTimeoutMs: 1_000, llmTimeoutMs: 1_000, maxIterations: 2, maxToolCalls: 3, totalTimeoutMs: 4_000 });
    mocks.openMcpSession.mockRejectedValue(new AgentError("mcp_unavailable", "safe MCP message", 503, { stage: "mcp_connect", mcpFailureCategory: "connection_refused", exceptionType: "TypeError", upstreamStatus: 503 }));
    try {
      const response = await POST(request({ message: "Find dinner" }));
      const body = await response.json() as { error: { correlationId: string } };
      expect(response.status).toBe(503);
      expect(body.error.correlationId).toBeTruthy();
      const diagnostic = JSON.parse(String(log.mock.calls[0]?.[0])) as Record<string, unknown>;
      expect(diagnostic).toMatchObject({ stage: "mcp_connect", mcpFailureCategory: "connection_refused", upstreamStatus: 503 });
      expect(JSON.stringify(diagnostic)).not.toContain("private-user-bearer");
    } finally { log.mockRestore(); }
  });
});
