import { describe, expect, it } from "vitest";
import { activeConversationStorageKey, chooseRestoredConversationId, restoredTextMessages } from "@/lib/agent/conversation-restoration";

describe("conversation restoration", () => {
  it("keeps the active conversation scoped to the authenticated user", () => {
    expect(activeConversationStorageKey("user-a")).not.toBe(activeConversationStorageKey("user-b"));
    expect(chooseRestoredConversationId("conversation-2", ["conversation-1", "conversation-2"])).toBe("conversation-2");
    expect(chooseRestoredConversationId("conversation-2", ["conversation-1"])).toBe("conversation-1");
  });

  it("restores only completed user and assistant messages without replaying tools", () => {
    const messages = restoredTextMessages([
      { role: "user", content: "Find dosa" },
      { role: "assistant", content: null },
      { role: "tool", content: "cart mutation result" },
      { role: "assistant", content: "Here is the recommendation." },
    ]);
    expect(messages.map(message => message.text)).toEqual(["Find dosa", "Here is the recommendation."]);
  });
});
