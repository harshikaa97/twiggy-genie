import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type { McpSession, McpTool } from "@/lib/agent/types";
import { AgentError } from "@/lib/agent/types";

export type McpFailureCategory = "dns" | "tls" | "connection_refused" | "timeout" | "redirect" | "http_rejection" | "protocol" | "unknown";

export function classifyMcpFailure(error: unknown): McpFailureCategory {
  const value = [error instanceof Error ? error.name : "", error instanceof Error ? error.message : "", typeof error === "object" && error !== null ? String((error as { code?: unknown }).code ?? "") : ""].join(" ").toLowerCase();
  if (/enotfound|eai_again|dns|name or service/.test(value)) return "dns";
  if (/certificate|tls|ssl|secure connection/.test(value)) return "tls";
  if (/econnrefused|connection refused/.test(value)) return "connection_refused";
  if (/timeout|timed out|aborterror|aborted/.test(value)) return "timeout";
  if (/redirect|redirection|location header/.test(value)) return "redirect";
  if (/http\s*\d{3}|status\s*[:=]?\s*\d{3}|unauthorized|forbidden|not found/.test(value)) return "http_rejection";
  if (/protocol|json-rpc|initialize|tools\/list|invalid response|streamable/.test(value)) return "protocol";
  return "unknown";
}

function upstreamStatus(error: unknown): number | undefined {
  const value = error instanceof Error ? error.message : String(error ?? "");
  const match = value.match(/(?:http|status)\D{0,12}(\d{3})/i);
  const status = match ? Number(match[1]) : undefined;
  return status && status >= 100 && status <= 599 ? status : undefined;
}

export async function openMcpSession(token: string, url: URL, timeoutMs: number): Promise<McpSession> {
  if (!token) throw new Error("An authenticated session is required for MCP access.");
  const client = new Client({ name: "twiggy-genie-web", version: "0.1.0" });
  const transport = new StreamableHTTPClientTransport(url, {
    ...mcpRequestOptions(token),
    reconnectionOptions: { maxReconnectionDelay: 0, initialReconnectionDelay: 0, reconnectionDelayGrowFactor: 1, maxRetries: 0 },
  });
  try {
    const deadline = Date.now() + timeoutMs;
    const remaining = () => Math.max(1, deadline - Date.now());
    await client.connect(transport, { timeout: remaining(), maxTotalTimeout: remaining() });
    const discovered = await client.listTools({}, { timeout: remaining(), maxTotalTimeout: remaining() });
    const tools = discovered.tools.map(tool => ({
      name: tool.name,
      description: tool.description,
      inputSchema: tool.inputSchema as Record<string, unknown>,
    })) satisfies McpTool[];
    return {
      tools,
      callTool: async (name, args, requestTimeout = timeoutMs) => client.callTool({ name, arguments: args }, undefined, { timeout: requestTimeout, maxTotalTimeout: requestTimeout }),
      close: async () => { await client.close(); },
    };
  } catch (error) {
    try { await client.close(); } catch { /* no open session to clean */ }
    throw new AgentError("mcp_unavailable", "Genie could not reach the food service. Please try again shortly.", 503, {
      stage: "mcp_connect",
      exceptionType: error instanceof Error ? error.name : "UnknownError",
      mcpFailureCategory: classifyMcpFailure(error),
      upstreamStatus: upstreamStatus(error),
    });
  }
}

export function mcpRequestOptions(token: string) {
  return { requestInit: { headers: { Authorization: `Bearer ${token}` }, redirect: "error" as const }, redirectPolicy: "same-origin" as const };
}
