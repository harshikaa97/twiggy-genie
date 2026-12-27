import { GENIE_SYSTEM_PROMPT } from "@/lib/genie-prompt";
import { AgentError, type AgentResponse, type GenieStreamEvent, type McpCallResult, type McpSession, type ModelMessage, type ToolActivity } from "@/lib/agent/types";
import { validateToolArguments, toProviderTools } from "@/lib/agent/schema";
import { selectToolsForIntent } from "@/lib/agent/tool-selection";
import type { CompletionCall, StreamingCompletionCall } from "@/lib/agent/llm";

const MUTATION_TOOLS = new Set(["add_to_cart", "update_cart_item", "remove_cart_item", "clear_cart", "set_cart_budget", "update_profile", "preview_order"]);
const MAX_TOOL_RESULT_CHARS = 12_000;
const MAX_ARGUMENT_CHARS = 16_000;
const MAX_CONTEXT_TURNS = 8;
const MAX_CONTEXT_CHARS = 24_000;

function safeValue(value: unknown, depth = 0): unknown {
  if (depth > 12) return "[nested data omitted]";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean" || value === null) return value;
  if (Array.isArray(value)) return value.map(child => safeValue(child, depth + 1));
  if (!value || typeof value !== "object") return value;
  const output: Record<string, unknown> = {};
  for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
    if (/token|password|authorization|secret|api[_-]?key|^debug$|^trace$|raw_response|response_metadata/i.test(key)) continue;
    output[key] = safeValue(child, depth + 1);
  }
  return output;
}

function resultData(result: McpCallResult): unknown {
  if (result.structuredContent !== undefined) {
    const value = safeValue(result.structuredContent);
    if (!result.isError && value && typeof value === "object" && !Array.isArray(value)) {
      const record = value as Record<string, unknown>;
      if (record.data && typeof record.data === "object" && Object.keys(record).every(key => ["data", "success", "message"].includes(key))) return record.data;
    }
    return value;
  }
  const textBlocks = (result.content ?? []).filter(block => block.type === "text" && typeof block.text === "string").map(block => block.text as string);
  if (textBlocks.length === 1) {
    try { return safeValue(JSON.parse(textBlocks[0] as string)); } catch { return (textBlocks[0] as string).slice(0, MAX_TOOL_RESULT_CHARS); }
  }
  return safeValue(textBlocks.join("\n"));
}

function errorCode(result: McpCallResult): string | undefined {
  const value = result.structuredContent;
  if (value && typeof value === "object") {
    const error = (value as Record<string, unknown>).error;
    if (error && typeof error === "object" && typeof (error as Record<string, unknown>).code === "string") return (error as Record<string, string>).code;
  }
  for (const block of result.content ?? []) {
    if (typeof block.text !== "string") continue;
    try {
      const parsed = JSON.parse(block.text) as { error?: { code?: unknown } };
      if (typeof parsed.error?.code === "string") return parsed.error.code;
    } catch { /* ordinary tool text */ }
  }
  return undefined;
}

function serializeResult(result: McpCallResult) {
  const data = resultData(result);
  let serialized = JSON.stringify(data);
  if (serialized.length > MAX_TOOL_RESULT_CHARS) serialized = `${serialized.slice(0, MAX_TOOL_RESULT_CHARS)}… [tool result truncated]`;
  return serialized;
}

export function serializeCompactResult(result: McpCallResult) {
  let data = resultData(result);
  let serialized = JSON.stringify(data);
  if (serialized.length <= MAX_TOOL_RESULT_CHARS) return serializeResult(result);
  while (serialized.length > MAX_TOOL_RESULT_CHARS && data && typeof data === "object" && !Array.isArray(data)) {
    const record = data as Record<string, unknown>;
    const candidate = Object.entries(record).filter(([key, value]) => ["items", "restaurants", "dishes", "results"].includes(key) && Array.isArray(value)).sort((a, b) => (b[1] as unknown[]).length - (a[1] as unknown[]).length)[0];
    if (!candidate) break;
    const [key, list] = candidate as [string, unknown[]];
    if (list.length <= 1) break;
    const keep = Math.max(1, Math.floor(list.length / 2));
    data = { ...record, [key]: [...list.slice(0, keep), { _omitted_items: list.length - keep, _note: "More results exist; pagination metadata is unchanged." }] };
    serialized = JSON.stringify(data);
  }
  return serialized.length <= MAX_TOOL_RESULT_CHARS ? serialized : JSON.stringify({ error: "tool_result_too_large", message: "The complete authoritative tool result was too large to pass to the model. Do not infer omitted values; ask to narrow the request." });
}

export function boundedHistory(history: ModelMessage[]): ModelMessage[] {
  const turns: ModelMessage[][] = [];
  let current: ModelMessage[] = [];
  for (const message of history) {
    if (message.role === "user" && current.length) { turns.push(current); current = []; }
    current.push(message);
  }
  if (current.length) turns.push(current);
  const valid = turns.filter(turn => {
    const calls = new Set<string>();
    const results = new Set<string>();
    for (const message of turn) {
      if (message.role === "assistant") for (const call of message.tool_calls ?? []) calls.add(call.id);
      if (message.role === "tool") {
        if (!calls.has(message.tool_call_id) || results.has(message.tool_call_id)) return false;
        results.add(message.tool_call_id);
      }
    }
    return calls.size === results.size;
  });
  const chosen: ModelMessage[][] = [];
  let chars = 0;
  for (const turn of valid.reverse()) {
    const size = turn.reduce((sum, message) => sum + (message.role === "tool" ? message.content.length : message.content?.length ?? 0), 0);
    if (chosen.length >= MAX_CONTEXT_TURNS || chars + size > MAX_CONTEXT_CHARS) continue;
    chosen.unshift(turn); chars += size;
  }
  return chosen.flat();
}

function parseArguments(raw: string) {
  if (raw.length > MAX_ARGUMENT_CHARS) throw new Error("Tool arguments exceeded the allowed size.");
  try { return JSON.parse(raw) as unknown; } catch { throw new Error("Tool arguments were not valid JSON."); }
}

function boundedDiscoveryArgs(name: string, args: Record<string, unknown>, message: string): Record<string, unknown> {
  const recommendation = /\b(find|search|recommend|suggest|help me choose|what should i eat|dinner|lunch|breakfast)\b/i.test(message);
  const asksForAll = /\b(all|full|complete|every|entire|whole|more results|page\s+\d+|\d+\s+(?:restaurants|dishes|options|results))\b/i.test(message);
  if (recommendation && !asksForAll && ["search_restaurants", "get_restaurant_menu"].includes(name)) return { ...args, page_size: 5 };
  return args;
}

export type OrchestrationLimits = { maxIterations: number; maxToolCalls: number; totalTimeoutMs: number; llmTimeoutMs: number; mcpTimeoutMs: number };
export type OrchestrationDeps = { complete: CompletionCall; completeStream?: StreamingCompletionCall; mcp: McpSession; now?: () => number };

export async function runAgent(userMessage: string, history: ModelMessage[], deps: OrchestrationDeps, limits: OrchestrationLimits, emit?: (event: GenieStreamEvent) => void): Promise<AgentResponse> {
  const started = (deps.now ?? Date.now)();
  const deadline = started + limits.totalTimeoutMs;
  const contextHistory = boundedHistory(history);
  const selectedTools = selectToolsForIntent(deps.mcp.tools, userMessage, contextHistory);
  const { providerTools } = toProviderTools(selectedTools);
  const exposedNames = new Set(providerTools.map(tool => tool.function.name));
  const definitions = new Map(deps.mcp.tools.filter(tool => exposedNames.has(tool.name)).map(tool => [tool.name, tool]));
  const messages: ModelMessage[] = [{ role: "system", content: GENIE_SYSTEM_PROMPT }, ...contextHistory, { role: "user", content: userMessage }];
  const turnStartIndex = messages.length - 1;
  const activities: ToolActivity[] = [];
  let totalCalls = 0;
  const successfulMutationNames: string[] = [];
  const completedReads = new Set<string>();

  for (let iteration = 0; iteration < limits.maxIterations; iteration += 1) {
    const remaining = deadline - (deps.now ?? Date.now)();
    if (remaining <= 0) throw new AgentError("agent_timeout", "Genie took too long to reach the food service. Please try again.", 504);
    let completion;
    try {
      completion = deps.completeStream && emit
        ? await deps.completeStream(messages, providerTools, Math.min(limits.llmTimeoutMs, remaining), iteration + 1, delta => emit({ type: "assistant_text_delta", delta }))
        : await deps.complete(messages, providerTools, Math.min(limits.llmTimeoutMs, remaining), iteration + 1);
    }
    catch (error) { if (error instanceof AgentError) throw new AgentError(error.code, error.message, error.status, { ...error.diagnostics, completedMutations: successfulMutationNames }); throw new AgentError("llm_unavailable", "Genie could not reach its AI service. Please try again shortly.", 503, { stage: "llm_request", iteration: iteration + 1, exceptionType: error instanceof Error ? error.name : "UnknownError", completedMutations: successfulMutationNames }); }
    messages.push(completion.message);
    const calls = completion.message.tool_calls ?? [];
    if (calls.length === 0) {
      if (!completion.message.content?.trim()) throw new AgentError("llm_empty_response", "Genie could not prepare a response. Please try again.");
      return { text: completion.message.content, messages, turn: messages.slice(turnStartIndex), activities };
    }
    if (totalCalls + calls.length > limits.maxToolCalls) throw new AgentError("tool_limit", "Genie reached its safe tool-use limit. Please try a more focused request.", 429);

    // Deliberately serial: cart writes and previews must not race one another.
    for (const call of calls) {
      totalCalls += 1;
      const name = call.function.name;
      emit?.({ type: "tool_started", toolName: safeToolName(name) });
      const tool = definitions.get(name);
      if (!tool || name === "confirm_order" || name === "place_order") {
        activities.push({ toolName: safeToolName(name), status: "rejected" });
        emit?.({ type: "tool_failed", toolName: safeToolName(name) });
        messages.push({ role: "tool", tool_call_id: call.id, content: JSON.stringify({ error: "This tool is not available to the assistant." }) });
        continue;
      }
      let args: Record<string, unknown>;
      try { args = boundedDiscoveryArgs(name, validateToolArguments(tool, parseArguments(call.function.arguments)), userMessage); }
      catch { activities.push({ toolName: name, status: "rejected" }); emit?.({ type: "tool_failed", toolName: name }); messages.push({ role: "tool", tool_call_id: call.id, content: JSON.stringify({ error: "Tool arguments were rejected by server validation." }) }); continue; }

      const left = deadline - (deps.now ?? Date.now)();
      if (left <= 0) throw new AgentError("agent_timeout", "Genie took too long while checking the food service. Please try again.", 504);
      const readKey = `${name}:${JSON.stringify(args)}`;
      if (!MUTATION_TOOLS.has(name) && completedReads.has(readKey)) {
        messages.push({ role: "tool", tool_call_id: call.id, content: JSON.stringify({ note: "Identical read result was already provided earlier in this response; use the previous matching tool result." }) });
        activities.push({ toolName: name, status: "complete" });
        continue;
      }
      try {
        const result = await deps.mcp.callTool(name, args, Math.min(limits.mcpTimeoutMs, left));
        const code = errorCode(result);
        if (result.isError && MUTATION_TOOLS.has(name) && ["commerce_api_timeout", "commerce_api_unavailable", "unexpected_upstream_response"].includes(code ?? "")) {
          throw new AgentError("mutation_outcome_uncertain", "A cart or preview request may have reached the service. Genie did not retry it. Please review your cart and try again if needed.", 503, { stage: "mcp_tool", iteration: iteration + 1, toolName: name });
        }
        activities.push({ toolName: name, status: result.isError ? "failed" : "complete" });
        const compactResult = serializeCompactResult(result);
        if (result.isError) emit?.({ type: "tool_failed", toolName: name });
        else {
          const safeResult = resultData(result);
          emit?.({ type: "tool_completed", toolName: name, result: safeResult });
          if (["search_restaurants", "get_restaurant", "get_restaurant_menu", "get_dish"].includes(name)) emit?.({ type: "catalogue_results_available", result: safeResult });
          if (name === "preview_order") emit?.({ type: "order_preview_available", preview: safeResult });
          if (MUTATION_TOOLS.has(name) && name !== "preview_order") emit?.({ type: "cart_changed" });
        }
        if (!result.isError && !MUTATION_TOOLS.has(name)) completedReads.add(readKey);
        if (!result.isError && MUTATION_TOOLS.has(name)) successfulMutationNames.push(name);
        messages.push({ role: "tool", tool_call_id: call.id, content: compactResult });
      } catch (error) {
        if (error instanceof AgentError) throw error;
        if (MUTATION_TOOLS.has(name)) {
          const statusValue = error && typeof error === "object" ? (error as { status?: unknown; statusCode?: unknown }).status ?? (error as { statusCode?: unknown }).statusCode : undefined;
          const codeValue = error && typeof error === "object" ? (error as { code?: unknown }).code : undefined;
          throw new AgentError("mutation_outcome_uncertain", "A cart or preview request may have reached the service. Genie did not retry it. Please review your cart and try again if needed.", 503, { stage: "mcp_tool", iteration: iteration + 1, toolName: name, exceptionType: error instanceof Error ? error.name : "UnknownError", upstreamStatus: typeof statusValue === "number" && statusValue >= 100 && statusValue <= 599 ? statusValue : undefined, providerCode: typeof codeValue === "string" && /^[a-zA-Z0-9_.-]{1,80}$/.test(codeValue) ? codeValue : undefined });
        }
        activities.push({ toolName: name, status: "failed" });
        emit?.({ type: "tool_failed", toolName: name });
        messages.push({ role: "tool", tool_call_id: call.id, content: JSON.stringify({ error: "The MCP service could not complete this request. Do not assume it succeeded." }) });
      }
    }
  }
  throw new AgentError("iteration_limit", "Genie reached its safe response limit. Please try a more focused request.", 429);
}

function safeToolName(name: string) { return /^[A-Za-z0-9_-]{1,64}$/.test(name) ? name : "unavailable_tool"; }

