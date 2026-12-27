import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type { McpSession, McpTool } from "@/lib/agent/types";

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
    throw error;
  }
}

export function mcpRequestOptions(token: string) {
  return { requestInit: { headers: { Authorization: `Bearer ${token}` }, redirect: "error" as const }, redirectPolicy: "same-origin" as const };
}
