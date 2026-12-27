import { randomUUID } from "node:crypto";
import type { ModelMessage } from "@/lib/agent/types";

type Conversation = { ownerId: string; turns: ModelMessage[][]; updatedAt: number };
const TTL_MS = 2 * 60 * 60 * 1000;
const MAX_CONVERSATIONS = 500;
const MAX_TURNS = 8;

export class ConversationNotFoundError extends Error {}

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

  append(ownerId: string, id: string, turn: ModelMessage[]) {
    const record = this.records.get(id);
    if (!record || record.ownerId !== ownerId) throw new ConversationNotFoundError("Conversation was not found or has expired.");
    record.turns.push(turn);
    record.turns = record.turns.slice(-MAX_TURNS);
    record.updatedAt = Date.now();
  }

  clear() { this.records.clear(); }
}

export const conversationStore = new ConversationStore();
