"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { AlertCircle, LoaderCircle, MessageCircle, Send, Sparkles } from "lucide-react";

type Activity = { toolName: string; status: "complete" | "failed" | "rejected" };
type ChatMessage = { id: string; role: "user" | "assistant"; text: string; activities?: Activity[] };
type ChatResponse = { conversationId?: string; assistantMessage?: string; toolActivity?: Activity[]; error?: { code?: string; message?: string; mutationMayHaveCompleted?: boolean } };
const prompts = ["Find me a vegetarian dinner under ₹300.", "Show me highly rated restaurants near me.", "Find Jain-friendly meals.", "Help me order lunch within my budget.", "Track my latest order."];

export function ChatWorkspace() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [conversationId, setConversationId] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [retryText, setRetryText] = useState<string>();
  const [retryAllowed, setRetryAllowed] = useState(false);
  const [retryAfterAt, setRetryAfterAt] = useState<number>();
  const [waitSeconds, setWaitSeconds] = useState(0);
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages, busy]);
  useEffect(() => {
    const reset = () => { setMessages([]); setConversationId(undefined); setDraft(""); setError(""); setRetryText(undefined); setRetryAllowed(false); setRetryAfterAt(undefined); };
    window.addEventListener("genie:new-chat", reset);
    return () => window.removeEventListener("genie:new-chat", reset);
  }, []);
  useEffect(() => {
    if (!retryAfterAt) return;
    const tick = () => setWaitSeconds(Math.max(0, Math.ceil((retryAfterAt - Date.now()) / 1_000)));
    tick(); const timer = window.setInterval(tick, 1_000); return () => window.clearInterval(timer);
  }, [retryAfterAt]);

  async function sendMessage(value: string, retry = false) {
    const message = value.trim();
    if (!message || busy || waitSeconds > 0) return;
    setDraft(""); setError(""); setBusy(true); setRetryAfterAt(undefined); setWaitSeconds(0);
    if (!retry) { const userItem: ChatMessage = { id: crypto.randomUUID(), role: "user", text: message }; setMessages(current => [...current, userItem]); }
    try {
      const response = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message, ...(conversationId ? { conversationId } : {}) }) });
      const data = await response.json() as ChatResponse;
      if (!response.ok) {
        if (data.error?.code === "conversation_expired") { setConversationId(undefined); setMessages([]); }
        setRetryText(message);
        setRetryAllowed(!data.error?.mutationMayHaveCompleted);
        const seconds = Number(response.headers.get("retry-after"));
        if (response.status === 429 && Number.isFinite(seconds) && seconds > 0) setRetryAfterAt(Date.now() + seconds * 1_000);
        const rateLimit = response.status === 429 ? (seconds > 0 ? `Genie is rate limited. Please wait ${Math.ceil(seconds)} seconds, then retry.` : "Genie is rate limited right now. Please wait briefly, then retry.") : data.error?.message || "Genie could not complete that request.";
        const mutationNote = data.error?.mutationMayHaveCompleted ? " A cart change may already have completed; the live cart has been refreshed. Check it before retrying." : "";
        throw new Error(`${rateLimit}${mutationNote}`);
      }
      if (typeof data.assistantMessage !== "string" || typeof data.conversationId !== "string") throw new Error("Genie returned an incomplete response. Please try again.");
      setConversationId(data.conversationId);
      setRetryText(undefined); setRetryAllowed(false);
      setMessages(current => [...current, { id: crypto.randomUUID(), role: "assistant", text: data.assistantMessage as string, activities: data.toolActivity ?? [] }]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Connection interrupted. Please try again.");
    } finally {
      // A timeout can be ambiguous for cart writes, so always reconcile the visible cart.
      window.dispatchEvent(new Event("genie:cart-refresh"));
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) { event.preventDefault(); void sendMessage(draft); }

  return <section className="flex min-h-0 min-w-0 flex-1 flex-col">
    <header className="flex items-center gap-3 border-b border-stone-200 bg-white px-5 py-4"><div className="grid h-9 w-9 place-items-center rounded-xl bg-orange-50 text-genie-600"><Sparkles size={18}/></div><div><h1 className="text-sm font-semibold">Your Genie</h1><p className="text-xs text-stone-500">Real restaurant and cart information, from your account.</p></div></header>
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-6 sm:px-8">
      {messages.length === 0 ? <div className="m-auto flex w-full max-w-2xl flex-col items-center py-8 text-center"><div className="mb-5 grid h-16 w-16 place-items-center rounded-[22px] bg-gradient-to-br from-orange-100 to-orange-50 text-genie-600"><MessageCircle size={29}/></div><p className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[.16em] text-genie-700"><Sparkles size={13}/> Your food companion</p><h2 className="text-3xl font-semibold tracking-tight sm:text-4xl">What sounds good today?</h2><p className="mt-3 max-w-md text-sm leading-6 text-stone-500 sm:text-base">Ask Genie to discover food, manage your cart, check your budget, or look up an order.</p><div className="mt-8 grid w-full gap-2 sm:grid-cols-2">{prompts.map(prompt => <button key={prompt} onClick={() => void sendMessage(prompt)} disabled={busy} className="rounded-2xl border border-stone-200 bg-white px-4 py-3 text-left text-sm text-stone-700 shadow-sm transition hover:border-orange-200 hover:bg-orange-50 disabled:opacity-50"><span className="mr-2 text-genie-600">✦</span>{prompt}</button>)}</div></div> : <div className="mx-auto w-full max-w-3xl space-y-5">{messages.map(item => <article key={item.id} className={item.role === "user" ? "ml-auto max-w-[88%] rounded-2xl rounded-br-md bg-genie-500 px-4 py-3 text-sm leading-6 text-white" : "max-w-[94%]"}>{item.role === "assistant" ? <div className="flex gap-3"><span className="mt-1 grid h-8 w-8 shrink-0 place-items-center rounded-xl bg-orange-50 text-genie-600"><Sparkles size={16}/></span><div className="min-w-0 flex-1"><div className="whitespace-pre-wrap rounded-2xl rounded-bl-md border border-stone-100 bg-white px-4 py-3 text-sm leading-6 shadow-sm">{item.text}</div>{item.activities && item.activities.length > 0 && <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Tool activity">{item.activities.map((activity, index) => <span key={`${activity.toolName}-${index}`} className={`rounded-full px-2.5 py-1 text-[11px] font-medium ${activity.status === "complete" ? "bg-emerald-50 text-emerald-800" : activity.status === "failed" ? "bg-amber-50 text-amber-900" : "bg-stone-100 text-stone-600"}`}>{activity.toolName.replaceAll("_", " ")} · {activity.status}</span>)}</div>}</div></div> : item.text}</article>)}</div>}
      {busy && <div className="mx-auto mt-4 flex w-full max-w-3xl items-center gap-2 text-sm text-stone-500" role="status"><LoaderCircle size={17} className="animate-spin text-genie-600"/>Genie is checking the food service…</div>}
      {error && <div className="mx-auto mt-4 flex w-full max-w-3xl items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950" role="alert"><AlertCircle size={17} className="mt-0.5 shrink-0"/><span className="flex-1">{error}</span>{retryAllowed && retryText && <button type="button" disabled={busy || waitSeconds > 0} onClick={() => void sendMessage(retryText, true)} className="shrink-0 rounded-lg border border-amber-300 px-3 py-1.5 text-xs font-semibold disabled:opacity-50">{waitSeconds > 0 ? `Retry in ${waitSeconds}s` : "Retry"}</button>}</div>}
      <div ref={endRef}/>
    </div>
    <div className="border-t border-stone-200 bg-[#faf9f7] px-4 py-4 sm:px-8"><form onSubmit={submit} className="mx-auto w-full max-w-3xl rounded-2xl border border-stone-200 bg-white p-2 shadow-soft"><label htmlFor="chat-input" className="sr-only">Message Genie</label><textarea id="chat-input" value={draft} onChange={event => setDraft(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void sendMessage(draft); } }} disabled={busy || waitSeconds > 0} maxLength={4_000} rows={2} placeholder="Ask Genie to find your next favorite…" className="w-full resize-none bg-transparent px-3 py-2 text-sm outline-none placeholder:text-stone-400 disabled:opacity-60"/><div className="flex items-center justify-between border-t border-stone-100 px-2 pt-2"><span className="text-xs text-stone-400">{waitSeconds > 0 ? `Wait ${waitSeconds}s before retrying` : "Shift + Enter for a new line · up to 4,000 characters"}</span><button type="submit" disabled={busy || waitSeconds > 0 || !draft.trim()} className="inline-flex items-center gap-2 rounded-xl bg-genie-500 px-4 py-2 text-sm font-semibold text-white hover:bg-genie-600 disabled:cursor-not-allowed disabled:opacity-50">Send <Send size={14}/></button></div></form></div>
  </section>;
}
