import { AgentError } from "@/lib/agent/types";

function boundedInt(value: string | undefined, fallback: number, min: number, max: number): number {
  if (!value) return fallback;
  const number = Number(value);
  return Number.isInteger(number) && number >= min && number <= max ? number : fallback;
}

export type AgentConfig = {
  llmApiKey: string;
  llmBaseUrl: URL;
  llmModel: string;
  mcpUrl: URL;
  llmTimeoutMs: number;
  mcpTimeoutMs: number;
  maxIterations: number;
  maxToolCalls: number;
  totalTimeoutMs: number;
};

function serviceUrl(name: string, raw: string | undefined, fallback?: string): URL {
  try {
    const value = raw ?? fallback;
    if (!value) throw new Error("missing");
    const url = new URL(value);
    const localHttp = url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname);
    if ((!localHttp && url.protocol !== "https:") || url.username || url.password || url.hash || url.hostname.endsWith(".example")) throw new Error("invalid");
    return url;
  } catch {
    throw new AgentError("configuration_error", `${name} must be a valid HTTPS URL (HTTP is allowed only for localhost).`, 503);
  }
}

export function getAgentConfig(env: NodeJS.ProcessEnv = process.env): AgentConfig {
  const llmApiKey = env.LLM_API_KEY?.trim();
  const llmModel = env.LLM_MODEL?.trim();
  const llmBaseUrl = env.LLM_BASE_URL?.trim();
  const placeholder = (value: string | undefined) => !value || /^(replace[-_]|your[-_]|change[-_]?me)/i.test(value);
  if (!llmApiKey || !llmModel || !llmBaseUrl || placeholder(llmApiKey) || placeholder(llmModel) || placeholder(llmBaseUrl)) {
    throw new AgentError("configuration_error", "Genie AI is not configured yet. Please try again later.", 503);
  }
  return {
    llmApiKey,
    llmBaseUrl: serviceUrl("LLM_BASE_URL", llmBaseUrl),
    llmModel,
    mcpUrl: serviceUrl("MCP_SERVER_URL", env.MCP_SERVER_URL, "http://127.0.0.1:8001/mcp"),
    llmTimeoutMs: boundedInt(env.LLM_REQUEST_TIMEOUT_MS, 30_000, 1_000, 60_000),
    mcpTimeoutMs: boundedInt(env.MCP_REQUEST_TIMEOUT_MS, 45_000, 1_000, 60_000),
    maxIterations: boundedInt(env.AGENT_MAX_ITERATIONS, 5, 1, 8),
    maxToolCalls: boundedInt(env.AGENT_MAX_TOOL_CALLS, 8, 1, 16),
    totalTimeoutMs: boundedInt(env.AGENT_TOTAL_TIMEOUT_MS, 90_000, 5_000, 120_000),
  };
}
