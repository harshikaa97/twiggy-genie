import { describe, expect, it, vi } from "vitest";
import { runAgent } from "@/lib/agent/orchestrator";
import { convertToolSchema, toProviderTools, validateToolArguments } from "@/lib/agent/schema";
import { AgentError, type McpSession, type McpTool, type ModelMessage } from "@/lib/agent/types";
import { classifyMcpFailure, mcpRequestOptions } from "@/lib/agent/mcp-client";
import { ConversationNotFoundError, ConversationStore } from "@/lib/agent/conversations";
import { createOpenAICompatibleCaller, createOpenAICompatibleStreamer, type CompletionCall } from "@/lib/agent/llm";
import { getAgentConfig } from "@/lib/agent/config";
import { selectToolsForIntent } from "@/lib/agent/tool-selection";
import { serializeCompactResult, boundedHistory } from "@/lib/agent/orchestrator";

const schema: McpTool = {
  name: "add_to_cart",
  description: "Add a dish to the authenticated user's cart.",
  inputSchema: { type: "object", properties: { dish_id: { type: "string", minLength: 1 }, quantity: { type: "integer", minimum: 1, maximum: 50 } }, required: ["dish_id", "quantity"], additionalProperties: false },
};
const limits = { maxIterations: 4, maxToolCalls: 6, totalTimeoutMs: 30_000, llmTimeoutMs: 5_000, mcpTimeoutMs: 5_000 };
const call = (name: string, args: string, id = "tc-1") => ({ id, type: "function" as const, function: { name, arguments: args } });
function session(overrides: Partial<McpSession> = {}): McpSession {
  return { tools: [schema], callTool: vi.fn(async () => ({ structuredContent: { ok: true } })), close: vi.fn(async () => undefined), ...overrides };
}

describe("MCP tool schema boundary", () => {
  it("preserves JSON Schema constraints for provider tools", () => {
    const converted = convertToolSchema(schema).function.parameters;
    expect(converted.required).toEqual(["dish_id", "quantity"]);
    expect(converted.properties).toMatchObject({ dish_id: { type: "string", minLength: 1 }, quantity: { type: "integer", minimum: 1, maximum: 50 } });
    expect(converted.additionalProperties).toBe(false);
  });

  it("validates arguments against the discovered schema", () => {
    expect(validateToolArguments(schema, { dish_id: "D-1", quantity: 2 })).toEqual({ dish_id: "D-1", quantity: 2 });
    expect(() => validateToolArguments(schema, { dish_id: "D-1", quantity: 0 })).toThrow();
    expect(() => validateToolArguments(schema, { dish_id: "D-1", quantity: 2, headers: { authorization: "secret" } })).toThrow();
  });

  it("omits checkout confirmation and placement tools", () => {
    const { providerTools } = toProviderTools([schema, { name: "confirm_order", inputSchema: { type: "object" } }, { name: "place_order", inputSchema: { type: "object" } }]);
    expect(providerTools.map(tool => tool.function.name)).toEqual(["add_to_cart"]);
  });

  it("does not expose tools with unsupported schema constructs", () => {
    const { providerTools, rejected } = toProviderTools([{ name: "unsafe_schema", inputSchema: { type: "object", properties: {}, $ref: "#/$defs/anything" } }]);
    expect(providerTools).toHaveLength(0);
    expect(rejected).toEqual(["unsafe_schema"]);
  });

  it("drops nonessential metadata but preserves required constraints and semantic property descriptions", () => {
    const original = { title: "Large title", type: "object", properties: { diet: { type: "string", title: "Diet", description: "Optional filter that cannot weaken profile restrictions.", enum: ["veg", "jain"], default: "veg", examples: ["jain"] } }, required: ["diet"], additionalProperties: false };
    const converted = convertToolSchema({ name: "find", description: "Find nearby dishes.", inputSchema: original }).function;
    expect(JSON.stringify(converted.parameters).length).toBeLessThan(JSON.stringify(original).length);
    expect(JSON.stringify(converted)).not.toContain("Large title");
    expect(JSON.stringify(converted)).not.toContain("examples");
    expect(converted.parameters.required).toEqual(["diet"]);
    expect(converted.parameters.properties).toMatchObject({ diet: { type: "string", enum: ["veg", "jain"], description: "Optional filter that cannot weaken profile restrictions." } });
  });
});

describe("intent-aware tool selection", () => {
  const tools: McpTool[] = ["get_profile", "update_profile", "search_restaurants", "get_restaurant", "get_restaurant_menu", "get_dish", "get_cart", "add_to_cart", "update_cart_item", "remove_cart_item", "clear_cart", "set_cart_budget", "preview_order", "list_orders", "get_order_status", "confirm_order", "place_order"].map(name => ({ name, inputSchema: { type: "object", additionalProperties: false } }));
  it("selects a small discovery set, unions compound intent, and keeps checkout tools excluded", () => {
    expect(selectToolsForIntent(tools, "Find vegetarian dinner under ₹300").map(tool => tool.name)).toEqual(["search_restaurants", "get_restaurant", "get_restaurant_menu", "get_dish"]);
    const compound = selectToolsForIntent(tools, "Find a vegetarian dish and add one to my cart").map(tool => tool.name);
    expect(compound).toContain("search_restaurants"); expect(compound).toContain("add_to_cart");
    expect(compound).not.toContain("confirm_order"); expect(compound).not.toContain("place_order");
  });
  it("uses prior intent for contextual follow-ups and broadens safely when unclear", () => {
    const prior: ModelMessage[] = [{ role: "user", content: "Show me highly rated restaurants" }, { role: "assistant", content: "I found a few options." }];
    expect(selectToolsForIntent(tools, "Show its menu", prior).map(tool => tool.name)).toContain("get_restaurant_menu");
    expect(selectToolsForIntent(tools, "help", []).map(tool => tool.name)).toHaveLength(15);
  });
});

describe("tool result and context compaction", () => {
  it("prefers structured content and preserves dietary/allergen safety fields", () => {
    const value = { restaurants: [{ restaurant_id: "R1", name: "Cafe", rating: 4.7, price_range: "₹₹", available: true, eta_minutes: 25, items: [{ dish_id: "D1", name: "Dosa", price: "180", diet: "veg", jain_friendly: true, allergens: ["dairy"], available: true }] }], page: 1, page_size: 5 };
    const serialized = serializeCompactResult({ structuredContent: value, content: [{ type: "text", text: JSON.stringify({ duplicated: "large irrelevant duplicate" }) }] });
    expect(serialized).toContain('"dish_id":"D1"'); expect(serialized).toContain('"allergens":["dairy"]'); expect(serialized).toContain('"eta_minutes":25');
    expect(serialized).not.toContain("duplicated");
  });
  it("keeps oversized JSON valid and explicitly marks omitted paginated items", () => {
    const value = { page: 1, page_size: 4, total: 4, items: Array.from({ length: 4 }, (_, index) => ({ dish_id: `D${index}`, name: "x".repeat(5_000), allergens: ["peanut"] })) };
    const compact = serializeCompactResult({ structuredContent: value });
    expect(compact.length).toBeLessThan(JSON.stringify(value).length * 0.6);
    const parsed = JSON.parse(compact) as { page: number; total: number; items: Array<Record<string, unknown>> };
    expect(parsed.page).toBe(1); expect(parsed.total).toBe(4); expect(parsed.items.some(item => "_omitted_items" in item)).toBe(true);
    expect(parsed.items[0]?.allergens).toEqual(["peanut"]);
  });
  it("bounds context to recent complete tool-call/result turns", () => {
    const context: ModelMessage[] = [{ role: "user", content: "old" }, { role: "assistant", content: null, tool_calls: [call("get_dish", "{}", "a")] }, { role: "tool", tool_call_id: "a", content: "result" }, { role: "user", content: "latest" }, { role: "assistant", content: "answer" }];
    expect(boundedHistory(context)).toEqual(context);
    expect(boundedHistory(context.slice(0, 2))).toEqual([]);
  });
});

describe("configurable provider boundary", () => {
  it("accumulates fragmented streaming text, tool calls, and arguments", async () => {
    const config = { llmApiKey: "secret-key", llmBaseUrl: new URL("https://llm.example/v1"), llmModel: "configured-model", mcpUrl: new URL("https://mcp.example/mcp"), llmTimeoutMs: 3_000, mcpTimeoutMs: 3_000, maxIterations: 2, maxToolCalls: 2, totalTimeoutMs: 5_000 };
    const chunks = [
      `data: ${JSON.stringify({ choices: [{ delta: { content: "Hel" } }] })}\n\n`,
      `data: ${JSON.stringify({ choices: [{ delta: { content: "lo", tool_calls: [{ index: 0, id: "call-", function: { name: "echo_", arguments: '{"value":' } }, { index: 1, id: "two", function: { name: "second", arguments: "{}" } }] } }] })}\n\n`,
      `data: ${JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, id: "1", function: { name: "synthetic", arguments: '"ok"}' } }] }, finish_reason: "tool_calls" }] })}\n\n`,
      "data: [DONE]\n\n",
    ];
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(new ReadableStream({ start(controller) { chunks.forEach(chunk => controller.enqueue(new TextEncoder().encode(chunk))); controller.close(); } }), { status: 200, headers: { "content-type": "text/event-stream" } }));
    const deltas: string[] = [];
    const result = await createOpenAICompatibleStreamer(config, fetchMock)([{ role: "user", content: "Hi" }], [convertToolSchema(schema)], 1_000, 1, delta => deltas.push(delta));
    expect(deltas.join("" )).toBe("Hello");
    expect(result.message.tool_calls).toEqual([
      { id: "call-1", type: "function", function: { name: "echo_synthetic", arguments: '{"value":"ok"}' } },
      { id: "two", type: "function", function: { name: "second", arguments: "{}" } },
    ]);
  });

  it("requires server-side LLM configuration", () => {
    expect(() => getAgentConfig({} as NodeJS.ProcessEnv)).toThrow("Genie AI is not configured yet.");
  });

  it("requires MCP_SERVER_URL in production and validates its transport path", () => {
    const base = { NODE_ENV: "production", APP_ENV: "production", LLM_API_KEY: "server-key", LLM_BASE_URL: "https://llm.test/v1", LLM_MODEL: "model" } as NodeJS.ProcessEnv;
    expect(() => getAgentConfig(base)).toThrow("MCP service is not configured");
    expect(() => getAgentConfig({ ...base, MCP_SERVER_URL: "https://mcp.test/" })).toThrow("/mcp Streamable HTTP endpoint");
    expect(() => getAgentConfig({ ...base, MCP_SERVER_URL: "http://127.0.0.1:8001/mcp" })).toThrow("HTTPS in production");
    expect(getAgentConfig({ ...base, MCP_SERVER_URL: "https://mcp.test/mcp" }).mcpUrl.pathname).toBe("/mcp");
  });

  it("classifies MCP transport failures without exposing their text", () => {
    expect(classifyMcpFailure(Object.assign(new Error("connect ECONNREFUSED"), { code: "ECONNREFUSED" }))).toBe("connection_refused");
    expect(classifyMcpFailure(new Error("getaddrinfo ENOTFOUND mcp.example"))).toBe("dns");
    expect(classifyMcpFailure(new Error("HTTP 401 from endpoint"))).toBe("http_rejection");
  });

  it("uses configured endpoint, key, and model without adding tool credentials to messages", async () => {
    const config = { llmApiKey: "provider-secret", llmBaseUrl: new URL("https://custom-llm.example/v1"), llmModel: "configured-model", mcpUrl: new URL("https://custom-mcp.example/mcp"), llmTimeoutMs: 3_000, mcpTimeoutMs: 3_000, maxIterations: 2, maxToolCalls: 2, totalTimeoutMs: 5_000 };
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ choices: [{ finish_reason: "stop", message: { role: "assistant", content: "Hello." } }] }), { status: 200 }));
    const complete = createOpenAICompatibleCaller(config, fetchMock);
    await complete([{ role: "user", content: "Hi" }], [], 1_000);
    expect(fetchMock).toHaveBeenCalledWith(new URL("https://custom-llm.example/v1/chat/completions"), expect.objectContaining({
      headers: expect.objectContaining({ Authorization: "Bearer provider-secret" }),
      body: expect.stringContaining('"model":"configured-model"'),
    }));
    expect(JSON.stringify(fetchMock.mock.calls[0]?.[1]?.body)).not.toContain("private-user-bearer");
  });

  it("omits tools and tool_choice when no tools are selected", async () => {
    const config = { llmApiKey: "secret-key", llmBaseUrl: new URL("https://llm.example/v1"), llmModel: "configured-model", mcpUrl: new URL("https://mcp.example/mcp"), llmTimeoutMs: 3_000, mcpTimeoutMs: 3_000, maxIterations: 2, maxToolCalls: 2, totalTimeoutMs: 5_000 };
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ choices: [{ finish_reason: "stop", message: { role: "assistant", content: "Hello." } }] }), { status: 200 }));

    await createOpenAICompatibleCaller(config, fetchMock)([{ role: "user", content: "Hi" }], []);

    const body = JSON.parse(fetchMock.mock.calls[0]?.[1]?.body as string) as Record<string, unknown>;
    expect(body).not.toHaveProperty("tools");
    expect(body).not.toHaveProperty("tool_choice");
    expect(body).toMatchObject({ model: "configured-model", stream: false });
  });

  it("preserves tools and automatic tool choice when tools are selected", async () => {
    const config = { llmApiKey: "secret-key", llmBaseUrl: new URL("https://llm.example/v1"), llmModel: "configured-model", mcpUrl: new URL("https://mcp.example/mcp"), llmTimeoutMs: 3_000, mcpTimeoutMs: 3_000, maxIterations: 2, maxToolCalls: 2, totalTimeoutMs: 5_000 };
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ choices: [{ finish_reason: "stop", message: { role: "assistant", content: "Okay." } }] }), { status: 200 }));
    const providerTool = convertToolSchema(schema);

    await createOpenAICompatibleCaller(config, fetchMock)([{ role: "user", content: "Add a dish" }], [providerTool]);

    const body = JSON.parse(fetchMock.mock.calls[0]?.[1]?.body as string) as Record<string, unknown>;
    expect(body.tools).toEqual([providerTool]);
    expect(body.tool_choice).toBe("auto");
    expect(body.stream).toBe(false);
  });

  it("keeps Groq 429 distinct, returns Retry-After, and reports only safe request metrics", async () => {
    const config = { llmApiKey: "secret-key", llmBaseUrl: new URL("https://api.groq.com/openai/v1"), llmModel: "configured-model", mcpUrl: new URL("https://mcp.example/mcp"), llmTimeoutMs: 3_000, mcpTimeoutMs: 3_000, maxIterations: 2, maxToolCalls: 2, totalTimeoutMs: 5_000 };
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ error: { code: "rate_limit_exceeded", message: "sensitive provider detail" } }), { status: 429, headers: { "retry-after": "7", "x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "7s" } }));
    await expect(createOpenAICompatibleCaller(config, fetchMock)([{ role: "user", content: "Hi" }], [], 1_000, 2)).rejects.toMatchObject({ status: 429, code: "llm_rate_limited", diagnostics: { stage: "llm_request", iteration: 2, upstreamStatus: 429, providerCode: "rate_limit_exceeded", retryAfter: "7", rateLimitRemainingTokens: "0" } });
  });

  it("maps provider request/schema rejection to 502, not a false service 503", async () => {
    const config = { llmApiKey: "secret-key", llmBaseUrl: new URL("https://api.groq.com/openai/v1"), llmModel: "configured-model", mcpUrl: new URL("https://mcp.example/mcp"), llmTimeoutMs: 3_000, mcpTimeoutMs: 3_000, maxIterations: 2, maxToolCalls: 2, totalTimeoutMs: 5_000 };
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ error: { code: "invalid_request_error", message: "must not be logged" } }), { status: 400 }));
    await expect(createOpenAICompatibleCaller(config, fetchMock)([{ role: "user", content: "Hi" }], [convertToolSchema(schema)], 1_000, 1)).rejects.toMatchObject({ status: 502, code: "llm_unavailable", diagnostics: { stage: "llm_request", upstreamStatus: 400, providerCode: "invalid_request_error", iteration: 1, toolCount: 1 } });
  });
});

describe("agent orchestration", () => {
  it("rejects an unknown model-selected tool without invoking MCP", async () => {
    const mcp = session();
    const complete = vi.fn<CompletionCall>().mockResolvedValueOnce({ message: { role: "assistant", content: null, tool_calls: [call("invented_tool", "{} ")] }, finishReason: "tool_calls" }).mockResolvedValueOnce({ message: { role: "assistant", content: "I could not run that request." }, finishReason: "stop" });
    const result = await runAgent("Find dinner", [], { complete, mcp }, limits);
    expect(mcp.callTool).not.toHaveBeenCalled();
    expect(result.activities).toEqual([{ toolName: "invented_tool", status: "rejected" }]);
  });

  it("stops after the configured iteration bound", async () => {
    const mcp = session();
    const complete: CompletionCall = async () => ({ message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", JSON.stringify({ dish_id: "D1", quantity: 1 }))] }, finishReason: "tool_calls" });
    await expect(runAgent("Add this", [], { complete, mcp }, { ...limits, maxIterations: 2 })).rejects.toMatchObject({ code: "iteration_limit" });
    expect(mcp.callTool).toHaveBeenCalledTimes(2);
  });

  it("executes multiple cart mutations sequentially", async () => {
    const active: number[] = [];
    let concurrent = 0;
    const mcp = session({ tools: [schema, { ...schema, name: "clear_cart", inputSchema: { type: "object", additionalProperties: false } }], callTool: vi.fn(async () => { concurrent += 1; active.push(concurrent); await new Promise(resolve => setTimeout(resolve, 5)); concurrent -= 1; return { structuredContent: { ok: true } }; }) });
    const complete: CompletionCall = vi.fn().mockResolvedValueOnce({ message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", JSON.stringify({ dish_id: "D1", quantity: 1 }), "one"), call("clear_cart", "{}", "two")] }, finishReason: "tool_calls" }).mockResolvedValueOnce({ message: { role: "assistant", content: "Done." }, finishReason: "stop" });
    await runAgent("Add one dish, then clear the cart", [], { complete, mcp }, limits);
    expect(active).toEqual([1, 1]);
  });

  it("stops on ambiguous MCP failures for cart mutations without retrying", async () => {
    const mcp = session({ callTool: vi.fn().mockRejectedValue(new Error("network broke")) });
    const complete: CompletionCall = vi.fn().mockResolvedValueOnce({ message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", JSON.stringify({ dish_id: "D1", quantity: 1 }))] }, finishReason: "tool_calls" }).mockResolvedValueOnce({ message: { role: "assistant", content: "The tool was unavailable." }, finishReason: "stop" });
    await expect(runAgent("Add this", [], { complete, mcp }, limits)).rejects.toMatchObject({ code: "mutation_outcome_uncertain" });
    expect(mcp.callTool).toHaveBeenCalledTimes(1);
  });

  it("does not replay a successful mutation after a later Groq rate limit and marks its outcome", async () => {
    const mcp = session();
    const complete: CompletionCall = vi.fn().mockResolvedValueOnce({ message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", JSON.stringify({ dish_id: "D1", quantity: 1 }))] }, finishReason: "tool_calls" }).mockRejectedValueOnce(new AgentError("llm_rate_limited", "Wait.", 429, { upstreamStatus: 429, retryAfter: "20" }));
    await expect(runAgent("Add this to my cart", [], { complete, mcp }, limits)).rejects.toMatchObject({ status: 429, diagnostics: { completedMutations: ["add_to_cart"] } });
    expect(mcp.callTool).toHaveBeenCalledTimes(1);
  });

  it("keeps user bearer credentials out of model messages and isolates transport auth", async () => {
    const tokenA = "private-user-token-A";
    const tokenB = "private-user-token-B";
    expect(mcpRequestOptions(tokenA).requestInit.headers.Authorization).toBe(`Bearer ${tokenA}`);
    expect(mcpRequestOptions(tokenB).requestInit.headers.Authorization).toBe(`Bearer ${tokenB}`);
    const observed: ModelMessage[][] = [];
    const mcp = session();
    const complete: CompletionCall = async messages => { observed.push(messages); return { message: { role: "assistant", content: "All set." }, finishReason: "stop" }; };
    await runAgent("Hello", [], { complete, mcp }, limits);
    expect(JSON.stringify(observed)).not.toContain(tokenA);
    expect(JSON.stringify(observed)).not.toContain(tokenB);
  });

  it("serializes a valid assistant tool call and matching tool result before the next Groq iteration", async () => {
    const seen: ModelMessage[][] = [];
    const mcp = session();
    const complete: CompletionCall = async messages => { seen.push(structuredClone(messages)); return seen.length === 1 ? { message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", JSON.stringify({ dish_id: "D1", quantity: 1 }), "groq-call-1")] }, finishReason: "tool_calls" } : { message: { role: "assistant", content: "Added." }, finishReason: "stop" }; };
    await runAgent("Add dish", [], { complete, mcp }, limits);
    expect(seen[1]?.at(-2)).toMatchObject({ role: "assistant", tool_calls: [{ id: "groq-call-1" }] });
    expect(seen[1]?.at(-1)).toMatchObject({ role: "tool", tool_call_id: "groq-call-1" });
  });

  it("bounds discovery page sizes for simple recommendations without changing explicit full-menu requests", async () => {
    const menuTool: McpTool = { name: "get_restaurant_menu", inputSchema: { type: "object", properties: { restaurant_id: { type: "string" }, page_size: { type: "integer", minimum: 1, maximum: 50 } }, required: ["restaurant_id"], additionalProperties: false } };
    const mcp = session({ tools: [menuTool] });
    const complete: CompletionCall = vi.fn().mockResolvedValueOnce({ message: { role: "assistant", content: null, tool_calls: [call("get_restaurant_menu", JSON.stringify({ restaurant_id: "R1", page_size: 50 }))] }, finishReason: "tool_calls" }).mockResolvedValueOnce({ message: { role: "assistant", content: "Here are a few options." }, finishReason: "stop" });
    await runAgent("Find a dinner recommendation", [], { complete, mcp }, limits);
    expect(mcp.callTool).toHaveBeenCalledWith("get_restaurant_menu", { restaurant_id: "R1", page_size: 5 }, expect.any(Number));
  });

  it("returns a bounded error when tool-call count is exceeded", async () => {
    const mcp = session();
    const complete: CompletionCall = async () => ({ message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", JSON.stringify({ dish_id: "D", quantity: 1 }), "a"), call("add_to_cart", JSON.stringify({ dish_id: "D", quantity: 1 }), "b")] }, finishReason: "tool_calls" });
    await expect(runAgent("Add", [], { complete, mcp }, { ...limits, maxToolCalls: 1 })).rejects.toMatchObject({ code: "tool_limit" });
    expect(mcp.callTool).not.toHaveBeenCalled();
  });

  it("handles service errors without leaking internals", async () => {
    const mcp = session({ callTool: vi.fn().mockResolvedValue({ isError: true, structuredContent: { error: { code: "validation_failed", message: "bad args", authorization: "secret" } } }) });
    const seen: ModelMessage[][] = [];
    const complete: CompletionCall = async messages => { seen.push(messages); return seen.length === 1 ? { message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", JSON.stringify({ dish_id: "D", quantity: 1 }))] }, finishReason: "tool_calls" } : { message: { role: "assistant", content: "The backend rejected that request." }, finishReason: "stop" }; };
    const result = await runAgent("Add", [], { complete, mcp }, limits);
    expect(result.activities[0]?.status).toBe("failed");
    expect(JSON.stringify(seen)).not.toContain("secret");
  });
});

describe("conversation user isolation", () => {
  it("does not return one user's conversation to another user", () => {
    const store = new ConversationStore();
    const id = store.start("user-a");
    store.append("user-a", id, [{ role: "user", content: "private context" }]);
    expect(store.history("user-a", id)).toEqual([{ role: "user", content: "private context" }]);
    expect(() => store.history("user-b", id)).toThrow(ConversationNotFoundError);
  });
});

describe("multi-turn context construction", () => {
  it("supports twenty consecutive turns with a stable conversation ID", async () => {
    const store = new ConversationStore(); const id = store.start("user-a"); const mcp = session({ tools: [] });
    const complete: CompletionCall = async messages => ({ message: { role: "assistant", content: `answer-${messages.filter(item => item.role === "user").length}` }, finishReason: "stop" });
    for (let turn = 1; turn <= 20; turn += 1) {
      const result = await runAgent(`Turn ${turn}`, store.history("user-a", id), { complete, mcp }, limits);
      store.append("user-a", id, result.turn);
    }
    expect(store.history("user-a", id).filter(message => message.role === "user")).toHaveLength(20);
    expect(store.history("user-a", id).at(-1)).toMatchObject({ role: "assistant", content: "answer-9" });
  });

  it("retains previous user and assistant turns across requests", async () => {
    const store = new ConversationStore();
    const id = store.start("user-a");
    const mcp = session({ tools: [] });
    const seen: ModelMessage[][] = [];
    const complete: CompletionCall = async messages => { seen.push(messages); return { message: { role: "assistant", content: `answer-${seen.length}` }, finishReason: "stop" }; };
    const first = await runAgent("Find a dosa", [], { complete, mcp }, limits); store.append("user-a", id, first.turn);
    const second = await runAgent("What about that one?", store.history("user-a", id), { complete, mcp }, limits); store.append("user-a", id, second.turn);
    await runAgent("How much was the previous dish?", store.history("user-a", id), { complete, mcp }, limits);
    expect(seen[1]?.map(message => message.role)).toEqual(expect.arrayContaining(["system", "user", "assistant"]));
    expect(seen[2]?.map(message => message.role)).toEqual(expect.arrayContaining(["system", "user", "assistant"]));
    expect(seen[2]).toEqual(expect.arrayContaining([{ role: "assistant", content: "answer-1" }, { role: "assistant", content: "answer-2" }]));
  });

  it("persists tool-call groups as context but never re-executes historical calls", async () => {
    const store = new ConversationStore(); const id = store.start("user-a"); const mcp = session();
    const complete: CompletionCall = vi.fn().mockResolvedValueOnce({ message: { role: "assistant", content: null, tool_calls: [call("add_to_cart", '{"dish_id":"D1","quantity":1}', "historical-call")] }, finishReason: "tool_calls" }).mockResolvedValueOnce({ message: { role: "assistant", content: "Added it." }, finishReason: "stop" }).mockResolvedValueOnce({ message: { role: "assistant", content: "The item is still in context." }, finishReason: "stop" });
    const first = await runAgent("Add the dosa", [], { complete, mcp }, limits); store.append("user-a", id, first.turn);
    const history = store.history("user-a", id);
    expect(history.map(message => message.role)).toEqual(["user", "assistant", "tool", "assistant"]);
    await runAgent("Tell me about that item", history, { complete, mcp }, limits);
    expect(mcp.callTool).toHaveBeenCalledTimes(1);
    expect((complete as ReturnType<typeof vi.fn>).mock.calls[2]?.[0]).toEqual(expect.arrayContaining([{ role: "assistant", content: null, tool_calls: [expect.objectContaining({ id: "historical-call" })] }]));
  });
});
