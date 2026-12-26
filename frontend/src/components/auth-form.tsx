"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";
import { ArrowRight, Eye, EyeOff, Sparkles } from "lucide-react";

type Props = { mode: "login" | "signup" };
const cities = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];

export function AuthForm({ mode }: Props) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    const form = new FormData(event.currentTarget);
    const payload = mode === "login"
      ? { email: form.get("email"), password: form.get("password") }
      : { email: form.get("email"), password: form.get("password"), name: form.get("name"), city: form.get("city"), diet: form.get("diet"), allergens: [], default_budget: "500.00" };
    try {
      const response = await fetch(`/api/auth/${mode}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      const body = await response.json() as { message?: string };
      if (!response.ok) throw new Error(body.message || "Could not continue. Please try again.");
      router.replace("/"); router.refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Network error. Please try again."); }
    finally { setBusy(false); }
  }
  return <main className="min-h-screen grid lg:grid-cols-[1.05fr_.95fr] bg-white">
    <section className="relative hidden overflow-hidden bg-[#fff5e9] p-12 lg:flex lg:flex-col lg:justify-between">
      <div className="absolute -right-20 top-24 h-80 w-80 rounded-full bg-[#ffd6ab]/50 blur-3xl" />
      <Link href="/login" className="relative flex w-fit items-center gap-2 text-lg font-black tracking-tight"><span className="grid h-10 w-10 place-items-center rounded-2xl bg-genie-500 text-white"><Sparkles size={21}/></span>genie<span className="text-genie-600">.</span></Link>
      <div className="relative max-w-lg"><p className="mb-5 text-sm font-bold uppercase tracking-[.2em] text-genie-700">A little magic, a lot of good food</p><h1 className="text-5xl font-semibold leading-[1.08] tracking-tight text-[#34251b]">Your cravings,<br/>considered.</h1><p className="mt-6 max-w-md text-lg leading-8 text-[#735f50]">Find meals that feel right for your taste, your needs, and your budget.</p><div className="mt-10 flex items-center gap-3 rounded-2xl border border-orange-100 bg-white/80 p-4 shadow-soft"><div className="grid h-10 w-10 place-items-center rounded-xl bg-genie-100 text-genie-700">✦</div><div><p className="text-sm font-semibold">Thoughtful by design</p><p className="text-xs text-stone-500">Your preferences stay yours.</p></div></div></div>
      <p className="relative text-xs text-stone-500">Made for the way you like to eat.</p>
    </section>
    <section className="flex min-h-screen items-center justify-center px-6 py-12"><div className="w-full max-w-md">
      <Link href="/login" className="mb-12 flex w-fit items-center gap-2 font-black lg:hidden"><span className="grid h-9 w-9 place-items-center rounded-xl bg-genie-500 text-white"><Sparkles size={19}/></span>genie<span className="text-genie-600">.</span></Link>
      <p className="text-sm font-semibold text-genie-700">{mode === "login" ? "Welcome back" : "Let’s get you set up"}</p><h2 className="mt-2 text-3xl font-semibold tracking-tight">{mode === "login" ? "Sign in to Genie" : "Create your account"}</h2><p className="mt-2 text-sm text-stone-500">{mode === "login" ? "Your next lovely meal is just a thought away." : "A few details help us make better suggestions."}</p>
      <form onSubmit={submit} className="mt-8 space-y-4">
        {mode === "signup" && <><label className="block text-sm font-medium">Your name<input name="name" required maxLength={120} className="mt-1.5 w-full rounded-xl border border-stone-200 px-4 py-3" placeholder="How should we call you?"/></label><div className="grid grid-cols-2 gap-3"><label className="block text-sm font-medium">City<select name="city" required className="mt-1.5 w-full rounded-xl border border-stone-200 bg-white px-3 py-3">{cities.map(city => <option key={city}>{city}</option>)}</select></label><label className="block text-sm font-medium">Food preference<select name="diet" required className="mt-1.5 w-full rounded-xl border border-stone-200 bg-white px-3 py-3"><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label></div><p className="rounded-xl bg-orange-50 p-3 text-xs leading-5 text-orange-900">Allergens start empty. You can add them in Profile; removing them later requires trusted confirmation.</p></>}
        <label className="block text-sm font-medium">Email address<input name="email" required type="email" autoComplete="email" maxLength={254} className="mt-1.5 w-full rounded-xl border border-stone-200 px-4 py-3" placeholder="you@example.com"/></label>
        <label className="block text-sm font-medium">Password<span className="relative mt-1.5 block"><input name="password" required type={showPassword ? "text" : "password"} autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={8} maxLength={128} className="w-full rounded-xl border border-stone-200 px-4 py-3 pr-12" placeholder="At least 8 characters"/><button type="button" aria-label={showPassword ? "Hide password" : "Show password"} onClick={() => setShowPassword(!showPassword)} className="absolute right-3 top-3 text-stone-500">{showPassword ? <EyeOff size={19}/> : <Eye size={19}/>}</button></span></label>
        {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</p>}
        <button disabled={busy} className="flex w-full items-center justify-center gap-2 rounded-xl bg-genie-500 px-4 py-3.5 font-semibold text-white transition hover:bg-genie-600 disabled:opacity-60">{busy ? "One moment…" : mode === "login" ? "Sign in" : "Create account"}<ArrowRight size={18}/></button>
      </form>
      <p className="mt-6 text-center text-sm text-stone-500">{mode === "login" ? "New to Genie?" : "Already have an account?"} <Link className="font-semibold text-genie-700 hover:underline" href={mode === "login" ? "/signup" : "/login"}>{mode === "login" ? "Create account" : "Sign in"}</Link></p>
    </div></section>
  </main>;
}
