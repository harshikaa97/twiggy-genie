import { randomUUID } from "node:crypto";
import type { ModelMessage } from "@/lib/agent/types";
import { upstream } from "@/lib/api";

type Conversation = { ownerId: string; turns: ModelMessage[][]; updatedAt: number };
const TTL_MS = 2 * 60 * 60 * 1000;
const MAX_CONVERSATIONS = 500;
const MAX_TURNS = 64;

export class ConversationNotFoundError extends Error {}
export class ConversationStorageError extends Error {}

export class ConversationStore {
  private readonly records = new Map<string, Conversation>();

  private prune(now = Date.now()) {
    for (const [id, record] of this.records) if (now - record.updatedAt > TTL_MS) this.records.delete(id);
    while (this.records.size > MAX_CONVERSATIONS) this.records.delete(this.records.keys().next().value as string);
  }

  start(ownerId: string): string {
    this.prune();
    const id = randomUUID();
    this.records.set(id, { ownerId, turns: [], updatedAt: Date.now() });
    this.prune();
    return id;
  }

  history(ownerId: string, id: string): ModelMessage[] {
    this.prune();
    const record = this.records.get(id);
    if (!record || record.ownerId !== ownerId) throw new ConversationNotFoundError("Conversation was not found or has expired.");
    record.updatedAt = Date.now();
    return record.turns.flat();
  }

  list(ownerId: string): Array<{ id: string; updatedAt: number; messageCount: number }> {
    this.prune();
    return [...this.records.entries()]
      .filter(([, record]) => record.ownerId === ownerId)
      .sort(([, a], [, b]) => b.updatedAt - a.updatedAt)
      .map(([id, record]) => ({ id, updatedAt: record.updatedAt, messageCount: record.turns.flat().length }));
  }

  append(ownerId: string, id: string, turn: ModelMessage[]) {
    const record = this.records.get(id);
    if (!record || record.ownerId !== ownerId) throw new ConversationNotFoundError("Conversation was not found or has expired.");
    record.turns.push(turn);
    record.turns = record.turns.slice(-MAX_TURNS);
    record.updatedAt = Date.now();
  }

  clear() { this.records.clear(); }
}

export class PersistentConversationStore {
  private async request(path: string, init: RequestInit, token: string): Promise<Response> {
    try { return await upstream(path, init, token); }
    catch { throw new ConversationStorageError("Conversation storage is temporarily unavailable."); }
  }
  private async json(response: Response) {
    let body: unknown;
    try { body = await response.json(); } catch { body = undefined; }
    const code = body && typeof body === "object" && !Array.isArray(body) ? (body as { error?: { code?: unknown } }).error?.code : undefined;
    if (response.status === 404 && code === "conversation_not_found") throw new ConversationNotFoundError("Conversation was not found.");
    if (!response.ok) throw new ConversationStorageError("Conversation storage is temporarily unavailable.");
    return body as Record<string, unknown> | unknown[];
  }
  async start(_ownerId: string, token: string): Promise<string> {
    const body = await this.json(await this.request("/conversations", { method: "POST" }, token));
    if (!body || Array.isArray(body) || typeof body.id !== "string") throw new ConversationStorageError("Conversation storage returned an invalid ID.");
    return body.id;
  }
  async history(_ownerId: string, id: string, token: string): Promise<ModelMessage[]> {
    const body = await this.json(await this.request(`/conversations/${encodeURIComponent(id)}`, {}, token));
    return body && !Array.isArray(body) && Array.isArray(body.messages) ? body.messages as ModelMessage[] : [];
  }
  async list(_ownerId: string, token: string) {
    const response = await this.request("/conversations", {}, token);
    const body = await this.json(response);
    return Array.isArray(body) ? body as Array<{ id: string; updatedAt: number; messageCount: number }> : [];
  }
  async append(_ownerId: string, id: string, turn: ModelMessage[], token: string) {
    await this.json(await this.request(`/conversations/${encodeURIComponent(id)}/turns`, { method: "POST", body: JSON.stringify({ messages: turn }) }, token));
  }
}

export const conversationStore = new PersistentConversationStore();
