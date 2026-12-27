import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ upstream: vi.fn() }));
vi.mock("@/lib/api", () => ({ upstream: mocks.upstream }));

import { ConversationNotFoundError, ConversationStorageError, PersistentConversationStore } from "@/lib/agent/conversations";

describe("persistent conversation error classification", () => {
  beforeEach(() => mocks.upstream.mockReset());

  it("maps only explicit conversation_not_found responses to not-found", async () => {
    mocks.upstream.mockResolvedValue(new Response(JSON.stringify({ error: { code: "conversation_not_found" } }), { status: 404 }));
    await expect(new PersistentConversationStore().history("user-a", "conversation-a", "token"))
      .rejects.toBeInstanceOf(ConversationNotFoundError);
  });

  it("maps generic upstream 404 responses to storage errors", async () => {
    mocks.upstream.mockResolvedValue(new Response(JSON.stringify({ error: { code: "http_error", status: 404 } }), { status: 404 }));
    await expect(new PersistentConversationStore().history("user-a", "conversation-a", "token"))
      .rejects.toBeInstanceOf(ConversationStorageError);
  });
});
