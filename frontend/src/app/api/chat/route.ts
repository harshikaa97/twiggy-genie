import { NextRequest, NextResponse } from "next/server";
import { sessionToken, upstream } from "@/lib/api";
import { hasSameOrigin } from "@/lib/security";
import { getAgentConfig } from "@/lib/agent/config";
import { AgentError, type GenieStreamEvent, type ModelMessage } from "@/lib/agent/types";
import { conversationStore, ConversationNotFoundError, ConversationStorageError } from "@/lib/agent/conversations";
import { openMcpSession } from "@/lib/agent/mcp-client";
import { runAgent } from "@/lib/agent/orchestrator";
import { callOpenAICompatible, createOpenAICompatibleStreamer } from "@/lib/agent/llm";
import { randomUUID } from "node:crypto";

export const runtime = "nodejs";
export const maxDuration = 150;
const MAX_MESSAGE_CHARS = 4_000;
const MAX_BODY_BYTES = 20_000;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export async function GET(request: NextRequest) {
  if (!hasSameOrigin(request, { allowMissingOrigin: true })) return NextResponse.json({ error: { code: "csrf_rejected", message: "Request origin could not be verified." } }, { status: 403 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ error: { code: "authentication_required", message: "Please sign in to view chat history." } }, { status: 401 });
  const identityResponse = await upstream("/auth/me", {}, token);
  if (!identityResponse.ok) return NextResponse.json({ error: { code: "session_expired", message: "Your session has expired. Please sign in again." } }, { status: 401 });
  const identity = await identityResponse.json() as { id?: string };
  if (!identity.id) return NextResponse.json({ error: { code: "identity_unavailable", message: "Genie could not verify your session." } }, { status: 503 });
  const conversationId = new URL(request.url).searchParams.get("conversationId");
  try {
    if (conversationId) {
      if (!UUID.test(conversationId)) return NextResponse.json({ error: { code: "invalid_conversation", message: "That conversation ID is invalid." } }, { status: 400 });
      return NextResponse.json({ conversationId, messages: await conversationStore.history(identity.id, conversationId, token) });
    }
    return NextResponse.json({ conversations: await conversationStore.list(identity.id, token) });
  } catch (error) {
    if (error instanceof ConversationNotFoundError) return NextResponse.json({ error: { code: "conversation_not_found", message: "That conversation is no longer available. Start a new chat to continue." } }, { status: 404 });
    if (error instanceof ConversationStorageError) return NextResponse.json({ error: { code: "conversation_storage_unavailable", message: "Genie could not load chat history. Please try again shortly." } }, { status: 503 });
    return NextResponse.json({ error: { code: "conversation_error", message: "Genie could not load chat history." } }, { status: 500 });
  }
}

export async function POST(request: NextRequest) {
  const correlationId = randomUUID();
  const requestStarted = Date.now();
  const wantsStream = request.headers.get("accept")?.includes("text/event-stream") ?? false;
  const diagnose = (stage: string, details: Record<string, unknown> = {}) => console.error(JSON.stringify({ event: "genie_chat_failure", correlationId, stage, elapsedMs: Date.now() - requestStarted, ...details }));
  if (!hasSameOrigin(request)) return NextResponse.json({ error: { code: "csrf_rejected", message: "Request origin could not be verified." } }, { status: 403 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ error: { code: "authentication_required", message: "Please sign in to chat with Genie." } }, { status: 401 });
  const length = Number(request.headers.get("content-length") ?? 0);
  if (length > MAX_BODY_BYTES) return NextResponse.json({ error: { code: "request_too_large", message: "That message is too large. Please shorten it and try again." } }, { status: 413 });

  let identity: { id: string };
  try {
    const response = await upstream("/auth/me", {}, token);
    if (!response.ok) {
      if (response.status === 401) return NextResponse.json({ error: { code: "session_expired", message: "Your session has expired. Please sign in again." } }, { status: 401 });
      diagnose("identity", { upstreamStatus: response.status });
      return NextResponse.json({ error: { code: "identity_unavailable", message: "Genie could not verify your session. Please try again shortly.", correlationId } }, { status: 503, headers: { "x-correlation-id": correlationId } });
    }
    identity = await response.json() as { id: string };
    if (!identity.id) throw new Error("Unexpected identity response");
  } catch (error) {
    diagnose("identity", { exceptionType: error instanceof Error ? error.name : "UnknownError" });
    return NextResponse.json({ error: { code: "identity_unavailable", message: "Genie could not verify your session. Please try again shortly.", correlationId } }, { status: 503, headers: { "x-correlation-id": correlationId } });
  }

  let input: { message: string; conversationId?: string };
  try {
    const rawBody = await request.text();
    if (new TextEncoder().encode(rawBody).byteLength > MAX_BODY_BYTES) return NextResponse.json({ error: { code: "request_too_large", message: "That message is too large. Please shorten it and try again." } }, { status: 413 });
    const body = JSON.parse(rawBody) as Record<string, unknown>;
    if (Object.keys(body).some(key => !["message", "conversationId"].includes(key)) || typeof body.message !== "string") throw new Error("invalid");
    const message = body.message.trim();
    if (!message || message.length > MAX_MESSAGE_CHARS) throw new Error("invalid");
    if (body.conversationId !== undefined && (typeof body.conversationId !== "string" || !UUID.test(body.conversationId))) throw new Error("invalid");
    input = { message, ...(typeof body.conversationId === "string" ? { conversationId: body.conversationId } : {}) };
  } catch {
    return NextResponse.json({ error: { code: "invalid_message", message: `Enter a message between 1 and ${MAX_MESSAGE_CHARS} characters.` } }, { status: 400 });
  }

  let conversationId = input.conversationId;
  let history: ModelMessage[];
  try {
    if (conversationId) history = await conversationStore.history(identity.id, conversationId, token);
    else { conversationId = await conversationStore.start(identity.id, token); history = []; }
  } catch (error) {
    if (error instanceof ConversationNotFoundError) return NextResponse.json({ error: { code: "conversation_not_found", message: "That conversation is no longer available. Start a new chat to continue." } }, { status: 404 });
    if (error instanceof ConversationStorageError) return NextResponse.json({ error: { code: "conversation_storage_unavailable", message: "Genie could not open this conversation. Please try again shortly." } }, { status: 503 });
    return NextResponse.json({ error: { code: "conversation_error", message: "Genie could not open this conversation." } }, { status: 500 });
  }

  let mcp: Awaited<ReturnType<typeof openMcpSession>> | undefined;
  let streamOwnsMcp = false;
  const startedAt = Date.now();
  let stage = "configuration";
  try {
    const config = getAgentConfig();
    stage = "mcp_connect";
    mcp = await openMcpSession(token, config.mcpUrl, Math.min(config.mcpTimeoutMs, config.totalTimeoutMs));
    const remaining = config.totalTimeoutMs - (Date.now() - startedAt);
    if (remaining <= 0) throw new AgentError("agent_timeout", "Genie took too long to connect to the food service. Please try again.", 504);
    stage = "orchestration";
    const limits = {
      maxIterations: config.maxIterations,
      maxToolCalls: config.maxToolCalls,
      totalTimeoutMs: remaining,
      llmTimeoutMs: Math.min(config.llmTimeoutMs, remaining),
      mcpTimeoutMs: Math.min(config.mcpTimeoutMs, remaining),
    };
    if (wantsStream) {
      streamOwnsMcp = true;
      const encoder = new TextEncoder();
      const stream = new ReadableStream({
        start(controller) {
          const send = (event: GenieStreamEvent) => controller.enqueue(encoder.encode(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`));
          void (async () => {
            send({ type: "request_started", conversationId });
            try {
              const result = await runAgent(input.message, history, { complete: callOpenAICompatible, completeStream: createOpenAICompatibleStreamer(config), mcp: mcp as NonNullable<typeof mcp> }, limits, send);
              await conversationStore.append(identity.id, conversationId as string, result.turn, token);
              send({ type: "assistant_completed", text: result.text, activities: result.activities });
            } catch (error) {
              const agentError = error instanceof AgentError ? error : new AgentError("chat_unavailable", "Genie could not complete that request. Please try again.", 503);
              send({ type: "error", code: agentError.code, message: agentError.message, mutationMayHaveCompleted: Boolean(agentError.diagnostics.completedMutations?.length) || agentError.code === "mutation_outcome_uncertain" });
            } finally {
              if (mcp) try { await mcp.close(); } catch { /* best effort */ }
              controller.close();
            }
          })();
        },
      });
      return new Response(stream, { headers: { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache, no-transform", Connection: "keep-alive", "x-correlation-id": correlationId } });
    }
    const result = await runAgent(input.message, history, { complete: callOpenAICompatible, mcp }, limits);
    await conversationStore.append(identity.id, conversationId as string, result.turn, token);
    return NextResponse.json({ conversationId, assistantMessage: result.text, toolActivity: result.activities }, { headers: { "x-correlation-id": correlationId } });
  } catch (error) {
    if (error instanceof AgentError) {
      const details = error.diagnostics;
      diagnose(details.stage ?? stage, { iteration: details.iteration, toolName: details.toolName, upstreamStatus: details.upstreamStatus, providerCode: details.providerCode, retryAfter: details.retryAfter, exceptionType: details.exceptionType, mcpFailureCategory: details.mcpFailureCategory, errorCode: error.code, requestChars: details.requestChars, toolSchemaChars: details.toolSchemaChars, toolResultChars: details.toolResultChars, messageCount: details.messageCount, toolCount: details.toolCount, rateLimitRemainingTokens: details.rateLimitRemainingTokens, rateLimitResetTokens: details.rateLimitResetTokens, mutationMayHaveCompleted: Boolean(details.completedMutations?.length) });
      const headers = new Headers({ "x-correlation-id": correlationId });
      if (details.retryAfter) headers.set("retry-after", details.retryAfter);
      const mutationMayHaveCompleted = Boolean(details.completedMutations?.length) || error.code === "mutation_outcome_uncertain";
      return NextResponse.json({ error: { code: error.code, message: error.message, correlationId, mutationMayHaveCompleted } }, { status: error.status, headers });
    }
    if (error instanceof ConversationNotFoundError) return NextResponse.json({ error: { code: "conversation_not_found", message: "That conversation is no longer available. Start a new chat to continue." } }, { status: 404 });
    if (error instanceof ConversationStorageError) return NextResponse.json({ error: { code: "conversation_storage_unavailable", message: "Genie could not save this conversation. Please try again shortly." } }, { status: 503 });
    const numericStatus = error && typeof error === "object" ? (error as { status?: unknown; statusCode?: unknown }).status ?? (error as { statusCode?: unknown }).statusCode : undefined;
    diagnose(stage, { upstreamStatus: typeof numericStatus === "number" && numericStatus >= 100 && numericStatus <= 599 ? numericStatus : undefined, exceptionType: error instanceof Error ? error.name : "UnknownError" });
    return NextResponse.json({ error: { code: stage === "mcp_connect" ? "mcp_unavailable" : "chat_unavailable", message: stage === "mcp_connect" ? "Genie could not reach the food service. Please try again shortly." : "Genie could not complete that request. Please try again shortly.", correlationId } }, { status: 503, headers: { "x-correlation-id": correlationId } });
  } finally {
    if (mcp && !streamOwnsMcp) try { await mcp.close(); } catch { /* connection cleanup is best-effort */ }
  }
}
