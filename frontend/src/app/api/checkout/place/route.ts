import { NextResponse } from "next/server";
import { hasSameOrigin } from "@/lib/security";
import { sessionToken, upstream, safeError } from "@/lib/api";
import { cookies } from "next/headers";

export async function POST(request: Request) {
  if (!hasSameOrigin(request as never)) return NextResponse.json({ message: "Request origin could not be verified." }, { status: 403 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Your session has expired." }, { status: 401 });
  const confirmation = (await cookies()).get("twiggy_checkout_confirmation")?.value;
  if (!confirmation) return NextResponse.json({ message: "Explicit checkout confirmation is required.", code: "confirmation_required" }, { status: 409 });
  try {
    const response = await upstream("/orders", { method: "POST", body: JSON.stringify({ confirmation_token: confirmation }) }, token);
    if (!response.ok) { const error = await safeError(response); return NextResponse.json({ message: error.message, code: error.code }, { status: error.status }); }
    const output = NextResponse.json(await response.json());
    output.cookies.set("twiggy_checkout_confirmation", "", { httpOnly: true, sameSite: "lax", secure: process.env.NODE_ENV === "production", path: "/", maxAge: 0 });
    return output;
  } catch { return NextResponse.json({ message: "Order placement outcome is uncertain. Check order history before retrying.", code: "placement_outcome_uncertain" }, { status: 503 }); }
}
