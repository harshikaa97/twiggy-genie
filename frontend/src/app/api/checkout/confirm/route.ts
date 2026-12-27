import { NextResponse } from "next/server";
import { hasSameOrigin } from "@/lib/security";
import { sessionToken, upstream, safeError } from "@/lib/api";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
export async function POST(request: Request) {
  if (!hasSameOrigin(request as never)) return NextResponse.json({ message: "Request origin could not be verified." }, { status: 403 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Your session has expired." }, { status: 401 });
  let body: { preview_id?: unknown; stage?: unknown };
  try { body = await request.json() as { preview_id?: unknown; stage?: unknown }; } catch { return NextResponse.json({ message: "Invalid checkout confirmation." }, { status: 400 }); }
  if (typeof body.preview_id !== "string" || !UUID.test(body.preview_id) || !["ordinary", "high_value"].includes(String(body.stage))) return NextResponse.json({ message: "Invalid checkout confirmation." }, { status: 400 });
  try {
    const response = await upstream("/orders/confirm", { method: "POST", body: JSON.stringify({ preview_id: body.preview_id, stage: body.stage, confirmed: true }) }, token);
    if (!response.ok) { const error = await safeError(response); return NextResponse.json({ message: error.message, code: error.code }, { status: error.status }); }
    const result = await response.json() as { status?: string; next_stage?: string | null; expires_at?: string | null; confirmation_token?: string | null };
    const output = NextResponse.json({ status: result.status, next_stage: result.next_stage ?? null, expires_at: result.expires_at ?? null });
    if (result.confirmation_token) output.cookies.set("twiggy_checkout_confirmation", result.confirmation_token, { httpOnly: true, sameSite: "lax", secure: process.env.NODE_ENV === "production", path: "/", maxAge: 600 });
    return output;
  } catch { return NextResponse.json({ message: "Checkout confirmation is unavailable." }, { status: 503 }); }
}
