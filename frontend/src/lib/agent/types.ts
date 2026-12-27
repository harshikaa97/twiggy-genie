export type JsonSchema = Record<string, unknown>;
export type McpTool = { name: string; description?: string; inputSchema: JsonSchema };
export type ToolActivity = { toolName: string; status: "complete" | "failed" | "rejected" };
export type GenieStreamEvent =
  | { type: "request_started"; conversationId?: string }
  | { type: "assistant_text_delta"; delta: string }
  | { type: "tool_started"; toolName: string }
  | { type: "tool_completed"; toolName: string; result?: unknown }
  | { type: "tool_failed"; toolName: string }
  | { type: "catalogue_results_available"; result: unknown }
  | { type: "cart_changed" }
  | { type: "order_preview_available"; preview: unknown }
  | { type: "assistant_completed"; text: string; activities: ToolActivity[] }
  | { type: "error"; code: string; message: string; mutationMayHaveCompleted?: boolean };

export type ModelToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
export type ModelMessage =
  | { role: "system" | "user"; content: string }
  | { role: "assistant"; content: string | null; tool_calls?: ModelToolCall[] }
  | { role: "tool"; tool_call_id: string; content: string };

export type McpCallResult = {
  isError?: boolean;
  content?: Array<{ type: string; text?: string; [key: string]: unknown }>;
  structuredContent?: unknown;
  [key: string]: unknown;
};

export type McpSession = {
  tools: McpTool[];
  callTool(name: string, args: Record<string, unknown>, timeoutMs?: number): Promise<McpCallResult>;
  close(): Promise<void>;
};

export type AgentResponse = { text: string; messages: ModelMessage[]; turn: ModelMessage[]; activities: ToolActivity[] };

export class AgentError extends Error {
  constructor(readonly code: string, message: string, readonly status = 502, readonly diagnostics: { stage?: string; iteration?: number; toolName?: string; upstreamStatus?: number; providerCode?: string; retryAfter?: string; exceptionType?: string; mcpFailureCategory?: string; requestChars?: number; toolSchemaChars?: number; toolResultChars?: number; messageCount?: number; toolCount?: number; rateLimitRemainingTokens?: string; rateLimitResetTokens?: string; completedMutations?: string[] } = {}) {
    super(message);
    this.name = "AgentError";
  }
}
