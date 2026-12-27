"use client";

import { useEffect, useState } from "react";
import { AlertCircle, LoaderCircle, ShoppingBag } from "lucide-react";

type Cart = { items: Array<{ item_id: string; name: string; quantity: number; unit_price: string; line_total: string }>; subtotal: string; total: string; hard_budget: string | null; warnings: string[] };
const money = (value: string) => `₹${Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export function LiveCart() {
  const [cart, setCart] = useState<Cart | null>(null); const [loading, setLoading] = useState(true); const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const refresh = () => { setLoading(true); setError(""); fetch("/api/cart", { cache: "no-store" }).then(async response => { const data = await response.json() as Cart & { message?: string }; if (!response.ok) throw new Error(data.message || "Could not load the cart."); if (active) setCart(data); }).catch(cause => { if (active) setError(cause instanceof Error ? cause.message : "Could not load the cart."); }).finally(() => { if (active) setLoading(false); }); };
    refresh();
    window.addEventListener("genie:cart-refresh", refresh);
    return () => { active = false; window.removeEventListener("genie:cart-refresh", refresh); };
  }, []);
  return <><div className="flex items-center justify-between border-b border-stone-100 p-5"><div className="flex items-center gap-2 font-semibold"><ShoppingBag size={18} className="text-genie-600"/>Live cart</div><span className="rounded-full bg-stone-100 px-2.5 py-1 text-xs text-stone-600">{cart?.items.length ?? 0}</span></div>
    {loading ? <div className="grid flex-1 content-center justify-items-center gap-3 text-sm text-stone-500"><LoaderCircle className="animate-spin" size={22}/>Fetching your cart…</div> : error ? <div role="alert" className="m-5 flex items-start gap-2 rounded-xl bg-amber-50 p-3 text-sm text-amber-900"><AlertCircle size={17} className="mt-0.5 shrink-0"/>{error}</div> : !cart?.items.length ? <div className="grid flex-1 content-center justify-items-center px-8 text-center"><div className="mb-4 grid h-14 w-14 place-items-center rounded-2xl bg-stone-100 text-stone-400"><ShoppingBag size={24}/></div><p className="font-semibold">Your cart is waiting</p><p className="mt-2 text-sm leading-6 text-stone-500">When you add something delicious, it’ll show up here.</p></div> : <div className="flex-1 space-y-3 overflow-y-auto p-4">{cart.items.map(item => <article key={item.item_id} className="rounded-xl border border-stone-100 p-3"><div className="flex justify-between gap-3 text-sm"><span className="font-medium">{item.name}</span><span className="shrink-0 font-semibold">{money(item.line_total)}</span></div><p className="mt-1 text-xs text-stone-500">{item.quantity} × {money(item.unit_price)}</p></article>)}{cart.warnings?.map((warning, index) => <p key={`${warning}-${index}`} className="rounded-lg bg-amber-50 p-2 text-xs text-amber-900">{warning}</p>)}</div>}
    <div className="border-t border-stone-100 p-5"><div className="flex justify-between text-sm"><span className="text-stone-500">Subtotal</span><span className="font-semibold">{cart ? money(cart.subtotal) : "—"}</span></div>{cart?.hard_budget && <p className="mt-2 text-xs text-stone-500">Hard budget: {money(cart.hard_budget)}</p>}<button disabled={!cart?.items.length} className="mt-4 w-full cursor-not-allowed rounded-xl bg-stone-100 py-3 text-sm font-semibold text-stone-400" title="Trusted checkout will be implemented in a later milestone">Checkout in a later milestone</button></div></>;
}
