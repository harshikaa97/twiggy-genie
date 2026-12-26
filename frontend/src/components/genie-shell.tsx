"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { History, LogOut, Menu, MessageCircle, PanelRightClose, PanelRightOpen, Plus, ShoppingBag, Sparkles, UserRound, X } from "lucide-react";
import type { User } from "@/lib/api";
import { LiveCart } from "@/components/live-cart";

export function GenieShell({ user, children }: { user: User; children: React.ReactNode }) {
  const [mobileNav, setMobileNav] = useState(false); const [cartOpen, setCartOpen] = useState(false); const router = useRouter(); const path = usePathname();
  useEffect(() => {
    let active = true;
    const check = async () => {
      try { const response = await fetch("/api/auth/session", { cache: "no-store" }); if (active && response.status === 401) { router.replace("/login"); router.refresh(); } }
      catch { /* Keep the current view during a transient network failure. */ }
    };
    const onFocus = () => { if (document.visibilityState === "visible") void check(); };
    const timer = window.setInterval(() => void check(), 60_000);
    document.addEventListener("visibilitychange", onFocus);
    return () => { active = false; window.clearInterval(timer); document.removeEventListener("visibilitychange", onFocus); };
  }, [router]);
  async function logout() { await fetch("/api/auth/logout", { method: "POST" }); router.replace("/login"); router.refresh(); }
  const nav = [{ href: "/", label: "New chat", icon: Plus }, { href: "/profile", label: "Profile", icon: UserRound }, { href: "/orders", label: "Order history", icon: History }];
  return <div className="flex h-dvh min-h-[600px] overflow-hidden bg-[#faf9f7]">
    {mobileNav && <button aria-label="Close navigation" onClick={() => setMobileNav(false)} className="fixed inset-0 z-30 bg-stone-900/30 lg:hidden"/>}
    <aside className={`fixed inset-y-0 left-0 z-40 flex w-[260px] shrink-0 flex-col border-r border-stone-200 bg-white p-4 transition-transform lg:static lg:translate-x-0 ${mobileNav ? "translate-x-0" : "-translate-x-full"}`}>
      <div className="flex items-center justify-between px-2 pb-8 pt-2"><Link href="/" className="flex items-center gap-2 text-xl font-black tracking-tight"><span className="grid h-9 w-9 place-items-center rounded-xl bg-genie-500 text-white"><Sparkles size={19}/></span>genie<span className="text-genie-600">.</span></Link><button className="rounded-lg p-2 text-stone-500 lg:hidden" onClick={() => setMobileNav(false)} aria-label="Close navigation"><X size={18}/></button></div>
      <nav className="space-y-1" aria-label="Main navigation">{nav.map(({href,label,icon:Icon}) => <Link key={href} onClick={() => setMobileNav(false)} href={href} className={`flex items-center gap-3 rounded-xl px-3 py-3 text-sm font-medium ${path === href ? "bg-genie-50 text-genie-700" : "text-stone-600 hover:bg-stone-50"}`}><Icon size={18}/>{label}</Link>)}</nav>
      <div className="mt-auto rounded-2xl bg-[#fff7ed] p-4"><div className="mb-2 flex items-center gap-2 text-sm font-semibold"><Sparkles size={16} className="text-genie-600"/>Your Genie is ready</div><p className="text-xs leading-5 text-stone-600">Tell us what sounds good. Smart suggestions are coming soon.</p></div>
      <div className="mt-4 flex items-center gap-3 border-t border-stone-100 px-2 pt-4"><div className="grid h-9 w-9 place-items-center rounded-full bg-stone-100 text-sm font-semibold text-stone-600">{user.email[0]?.toUpperCase()}</div><div className="min-w-0 flex-1"><p className="truncate text-xs font-semibold">{user.email}</p><p className="text-[11px] text-stone-500">Genie member</p></div><button onClick={logout} aria-label="Log out" title="Log out" className="rounded-lg p-2 text-stone-500 hover:bg-stone-100"><LogOut size={17}/></button></div>
    </aside>
    <div className="flex min-w-0 flex-1 flex-col">
      <header className="flex h-[68px] shrink-0 items-center justify-between border-b border-stone-200 bg-white/90 px-4 sm:px-6"><div className="flex items-center gap-3"><button aria-label="Open navigation" onClick={() => setMobileNav(true)} className="rounded-lg p-2 text-stone-600 hover:bg-stone-100 lg:hidden"><Menu size={20}/></button><div><p className="text-sm font-semibold">{path === "/profile" ? "Your profile" : path === "/orders" ? "Order history" : "A fresh start"}</p><p className="hidden text-xs text-stone-500 sm:block">A little more delicious, a little more you.</p></div></div><div className="flex items-center gap-2"><span className="hidden items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-700 sm:flex"><span className="h-1.5 w-1.5 rounded-full bg-emerald-500"/>Preferences protected</span><button onClick={() => setCartOpen(!cartOpen)} className="flex items-center gap-2 rounded-xl border border-stone-200 px-3 py-2 text-sm font-medium hover:bg-stone-50" aria-label="Toggle cart panel"><ShoppingBag size={17}/><span className="hidden sm:inline">Your cart</span>{cartOpen ? <PanelRightClose size={16}/> : <PanelRightOpen size={16}/>}</button></div></header>
      <main className="flex min-h-0 flex-1">{children}
        {cartOpen && <aside className="fixed inset-y-0 right-0 z-20 flex w-full max-w-[360px] flex-col border-l border-stone-200 bg-white shadow-xl sm:static sm:z-0 sm:shadow-none"><div className="flex justify-end border-b border-stone-100 px-3"><button aria-label="Close cart" onClick={() => setCartOpen(false)} className="rounded-lg p-2 hover:bg-stone-100"><X size={17}/></button></div><LiveCart/></aside>}
      </main>
    </div>
  </div>;
}

export function EmptyChat() {
  const suggestions = ["Find me a vegetarian dinner under ₹300.", "Show me highly rated restaurants near me.", "Find Jain-friendly meals.", "Help me order lunch within my budget.", "Track my latest order."];
  return <section className="flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-4 pb-6 pt-10 sm:px-8"><div className="my-auto flex w-full max-w-2xl flex-col items-center py-8 text-center"><div className="mb-5 grid h-16 w-16 place-items-center rounded-[22px] bg-gradient-to-br from-orange-100 to-orange-50 text-genie-600"><MessageCircle size={29}/></div><p className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[.16em] text-genie-700"><Sparkles size={13}/> Your food companion</p><h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">What sounds good today?</h1><p className="mt-3 max-w-md text-sm leading-6 text-stone-500 sm:text-base">Tell Genie what you’re in the mood for. Your preferences and budget will always be part of the conversation.</p>
      <div className="mt-8 grid w-full gap-2 sm:grid-cols-2">{suggestions.map(prompt => <button key={prompt} disabled title="Chat is coming in D3.2" className="rounded-2xl border border-stone-200 bg-white px-4 py-3 text-left text-sm text-stone-500 opacity-70 shadow-sm" ><span className="mr-2 text-genie-600">✦</span>{prompt}</button>)}</div>
      <form className="mt-8 w-full rounded-2xl border border-stone-200 bg-white p-2 shadow-soft" onSubmit={e => e.preventDefault()}><label htmlFor="chat-input" className="sr-only">Message Genie</label><textarea id="chat-input" disabled rows={2} placeholder="Ask Genie to find your next favorite…" className="w-full resize-none bg-transparent px-3 py-2 text-sm outline-none placeholder:text-stone-400"/><div className="flex items-center justify-between border-t border-stone-100 px-2 pt-2"><span className="text-xs text-stone-400">Chat assistant coming in D3.2</span><button type="button" disabled className="rounded-xl bg-genie-500 px-4 py-2 text-sm font-semibold text-white opacity-50">Send</button></div></form>
    </div></section>;
}
