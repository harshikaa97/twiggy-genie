import type { AgentConfig } from "@/lib/agent/config";
import { AgentError, type ModelMessage } from "@/lib/agent/types";
import type { ReturnTypeTools } from "@/lib/agent/provider-types";

export type ProviderTool = ReturnTypeTools;
export type Completion = { message: Extract<ModelMessage, { role: "assistant" }>; finishReason: string | null };
export type CompletionCall = (messages: ModelMessage[], tools: ProviderTool[], timeoutMs?: number, iteration?: number) => Promise<Completion>;
export type StreamingCompletionCall = (messages: ModelMessage[], tools: ProviderTool[], timeoutMs?: number, iteration?: number, onTextDelta?: (delta: string) => void) => Promise<Completion>;

type CompletionPayload = { choices?: Array<{ finish_reason?: string | null; message?: { role?: string; content?: unknown; tool_calls?: unknown } }>; usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number } };

function completionEndpoint(base: URL): URL {
  const path = base.pathname.replace(/\/+$/, "");
  if (path.endsWith("/chat/completions")) return base;
  base.pathname = `${path}/`;
  return new URL("chat/completions", base);
}

function parseMessage(value: unknown): Extract<ModelMessage, { role: "assistant" }> {
  if (!value || typeof value !== "object") throw new AgentError("llm_invalid_response", "The AI service returned an unexpected response. Please try again.");
  const raw = value as Record<string, unknown>;
  if (raw.role !== "assistant") throw new AgentError("llm_invalid_response", "The AI service returned an unexpected response. Please try again.");
  const content = typeof raw.content === "string" ? raw.content : null;
  let toolCalls: Extract<ModelMessage, { role: "assistant" }>["tool_calls"];
  if (raw.tool_calls !== undefined) {
    if (!Array.isArray(raw.tool_calls)) throw new AgentError("llm_invalid_response", "The AI service returned an unexpected response. Please try again.");
    toolCalls = raw.tool_calls.map(call => {
      if (!call || typeof call !== "object") throw new AgentError("llm_invalid_response", "The AI service returned an unexpected tool request.");
      const item = call as Record<string, unknown>;
      const fn = item.function as Record<string, unknown> | undefined;
      if (typeof item.id !== "string" || typeof fn?.name !== "string" || typeof fn.arguments !== "string") {
        throw new AgentError("llm_invalid_response", "The AI service returned an unexpected tool request.");
      }
      return { id: item.id, type: "function" as const, function: { name: fn.name, arguments: fn.arguments } };
    });
  }
  if (content === null && !toolCalls?.length) throw new AgentError("llm_invalid_response", "The AI service returned an empty response. Please try again.");
  return { role: "assistant", content, ...(toolCalls?.length ? { tool_calls: toolCalls } : {}) };
}

function buildRequestBody(model: string, messages: ModelMessage[], tools: ProviderTool[], stream: boolean) {
  return JSON.stringify({ model, messages, ...(tools.length > 0 ? { tools, tool_choice: "auto" } : {}), stream });
}

function messageShape(messages: ModelMessage[]) {
  return messages.map(message => message.role).join(",");
}

export function createOpenAICompatibleCaller(config: AgentConfig, fetchImpl: typeof fetch = fetch): CompletionCall {
  return async (messages, tools, timeoutMs, iteration) => {
  const requestBody = buildRequestBody(config.llmModel, messages, tools, false);
  const requestStartedAt = Date.now();
  const requestChars = requestBody.length;
  const toolSchemaChars = JSON.stringify(tools).length;
  const toolResultChars = messages.reduce((sum, message) => sum + (message.role === "tool" ? message.content.length : 0), 0);
  const response = await fetchImpl(completionEndpoint(new URL(config.llmBaseUrl)), {
    method: "POST",
    headers: { Authorization: `Bearer ${config.llmApiKey}`, "Content-Type": "application/json" },
    body: requestBody,
    signal: AbortSignal.timeout(timeoutMs ?? config.llmTimeoutMs),
    cache: "no-store",
    redirect: "error",
  }).catch((error: unknown) => { throw new AgentError("llm_unavailable", "Genie could not reach its AI service. Please try again shortly.", 503, { stage: "llm_request", iteration, exceptionType: error instanceof Error ? error.name : "UnknownError" }); });
  if (!response.ok) {
    let providerCode: string | undefined;
    try { const body = await response.clone().json() as { error?: { code?: unknown; type?: unknown } }; const code = body.error?.code ?? body.error?.type; if (typeof code === "string" && /^[a-zA-Z0-9_.-]{1,80}$/.test(code)) providerCode = code; } catch { /* never retain provider response body */ }
    const retryAfter = response.headers.get("retry-after")?.slice(0, 64);
    const status = response.status === 429 ? 429 : 503;
    const code = response.status === 429 ? "llm_rate_limited" : response.status === 401 || response.status === 403 ? "llm_auth_error" : "llm_unavailable";
    const message = response.status === 429 ? "Genie's AI service is rate limited. Please wait briefly and try again." : code === "llm_auth_error" ? "Genie's AI service could not authenticate. Please contact support." : "Genie's AI service is temporarily unavailable. Please try again shortly.";
    throw new AgentError(code, message, response.status >= 400 && response.status < 500 && response.status !== 429 ? 502 : status, { stage: "llm_request", iteration, upstreamStatus: response.status, providerCode, retryAfter, requestChars, toolSchemaChars, toolResultChars, messageCount: messages.length, toolCount: tools.length, rateLimitRemainingTokens: response.headers.get("x-ratelimit-remaining-tokens")?.slice(0, 32) ?? undefined, rateLimitResetTokens: response.headers.get("x-ratelimit-reset-tokens")?.slice(0, 32) ?? undefined });
  }
  const payload = await response.json().catch(() => null) as CompletionPayload | null;
  const choice = payload?.choices?.[0];
  if (!choice?.message) throw new AgentError("llm_invalid_response", "The AI service returned an unexpected response. Please try again.");
  try {
    const message = parseMessage(choice.message);
    console.info(JSON.stringify({ event: "genie_llm_payload", stage: "llm_response", iteration, elapsedMs: Date.now() - requestStartedAt, requestChars, toolSchemaChars, toolResultChars, messageCount: messages.length, messageRoles: messageShape(messages), toolCount: tools.length, promptTokens: payload?.usage?.prompt_tokens, completionTokens: payload?.usage?.completion_tokens, totalTokens: payload?.usage?.total_tokens }));
    return { message, finishReason: choice.finish_reason ?? null };
  }
  catch (error) { if (error instanceof AgentError) throw new AgentError(error.code, error.message, error.status, { stage: "llm_response_parse", iteration }); throw error; }
  };
}

export function createOpenAICompatibleStreamer(config: AgentConfig, fetchImpl: typeof fetch = fetch): StreamingCompletionCall {
  return async (messages, tools, timeoutMs, iteration, onTextDelta) => {
    const body = buildRequestBody(config.llmModel, messages, tools, true);
    const started = Date.now();
    const response = await fetchImpl(completionEndpoint(new URL(config.llmBaseUrl)), {
      method: "POST", headers: { Authorization: `Bearer ${config.llmApiKey}`, "Content-Type": "application/json" }, body,
      signal: AbortSignal.timeout(timeoutMs ?? config.llmTimeoutMs), cache: "no-store", redirect: "error",
    }).catch((error: unknown) => { throw new AgentError("llm_unavailable", "Genie could not reach its AI service. Please try again shortly.", 503, { stage: "llm_request", iteration, exceptionType: error instanceof Error ? error.name : "UnknownError" }); });
    if (!response.ok) {
      let providerCode: string | undefined;
      try { const value = await response.clone().json() as { error?: { code?: unknown; type?: unknown } }; const code = value.error?.code ?? value.error?.type; if (typeof code === "string" && /^[a-zA-Z0-9_.-]{1,80}$/.test(code)) providerCode = code; } catch { /* safe diagnostics only */ }
      const retryAfter = response.headers.get("retry-after")?.slice(0, 64);
      const code = response.status === 429 ? "llm_rate_limited" : response.status === 401 || response.status === 403 ? "llm_auth_error" : "llm_unavailable";
      const message = response.status === 429 ? "Genie's AI service is rate limited. Please wait briefly and try again." : code === "llm_auth_error" ? "Genie's AI service could not authenticate. Please contact support." : "Genie's AI service is temporarily unavailable. Please try again shortly.";
      throw new AgentError(code, message, response.status >= 400 && response.status < 500 && response.status !== 429 ? 502 : response.status === 429 ? 429 : 503, { stage: "llm_request", iteration, upstreamStatus: response.status, providerCode, retryAfter, requestChars: body.length, toolSchemaChars: JSON.stringify(tools).length, messageCount: messages.length, toolCount: tools.length });
    }
    if (!response.body) throw new AgentError("llm_invalid_response", "The AI service returned an unexpected response.");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = ""; let content = ""; let finishReason: string | null = null;
    const calls = new Map<number, { id: string; name: string; arguments: string }>();
    const consume = (line: string) => {
      if (!line.startsWith("data:")) return;
      const raw = line.slice(5).trim();
      if (!raw || raw === "[DONE]") return;
      let payload: { choices?: Array<{ finish_reason?: string | null; delta?: { content?: unknown; tool_calls?: Array<{ index?: number; id?: string; function?: { name?: string; arguments?: string } }> } }> };
      try { payload = JSON.parse(raw) as typeof payload; } catch { throw new AgentError("llm_invalid_response", "The AI service returned malformed streaming data."); }
      const choice = payload.choices?.[0]; if (!choice) return;
      if (choice.finish_reason) finishReason = choice.finish_reason;
      const delta = choice.delta;
      if (typeof delta?.content === "string") { content += delta.content; onTextDelta?.(delta.content); }
      for (const part of delta?.tool_calls ?? []) {
        const index = Number.isInteger(part.index) ? part.index as number : calls.size;
        const current = calls.get(index) ?? { id: "", name: "", arguments: "" };
        if (typeof part.id === "string") current.id += part.id;
        if (typeof part.function?.name === "string") current.name += part.function.name;
        if (typeof part.function?.arguments === "string") current.arguments += part.function.arguments;
        calls.set(index, current);
      }
    };
    try {
      while (true) {
        const next = await reader.read(); if (next.done) break;
        buffer += decoder.decode(next.value, { stream: true });
        const lines = buffer.split(/\r?\n/); buffer = lines.pop() ?? "";
        for (const line of lines) consume(line);
      }
      buffer += decoder.decode(); if (buffer.trim()) consume(buffer);
    } catch (error) {
      if (error instanceof AgentError) throw error;
      throw new AgentError("llm_unavailable", "Genie's AI response was interrupted. Please try again.", 503, { stage: "llm_stream", iteration, exceptionType: error instanceof Error ? error.name : "UnknownError" });
    }
    const toolCalls = [...calls.values()].map((call, index) => ({ id: call.id || `stream-call-${index}`, type: "function" as const, function: { name: call.name, arguments: call.arguments } }));
    const message = parseMessage({ role: "assistant", content: content || null, ...(toolCalls.length ? { tool_calls: toolCalls } : {}) });
    console.info(JSON.stringify({ event: "genie_llm_payload", stage: "llm_stream_response", iteration, elapsedMs: Date.now() - started, requestChars: body.length, toolSchemaChars: JSON.stringify(tools).length, messageCount: messages.length, messageRoles: messageShape(messages), toolCount: tools.length }));
    return { message, finishReason };
  };
}

export async function callOpenAICompatible(messages: ModelMessage[], tools: ProviderTool[], timeoutMs?: number): Promise<Completion> {
  const { getAgentConfig } = await import("@/lib/agent/config");
  return createOpenAICompatibleCaller(getAgentConfig())(messages, tools, timeoutMs);
}
