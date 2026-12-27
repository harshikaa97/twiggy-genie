export type RestorableHistoryMessage = { role?: string; content?: unknown };

export function activeConversationStorageKey(userId: string) {
  return `twiggy-genie:active-conversation:${userId}`;
}

export function chooseRestoredConversationId(storedId: string | null, availableIds: string[]) {
  return storedId && availableIds.includes(storedId) ? storedId : availableIds[0];
}

export function restoredTextMessages(history: RestorableHistoryMessage[]) {
  return history
    .filter(item => (item.role === "user" || item.role === "assistant") && typeof item.content === "string" && item.content.trim())
    .map(item => ({ role: item.role as "user" | "assistant", text: item.content as string }));
}
