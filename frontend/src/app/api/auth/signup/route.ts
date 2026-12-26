import { NextRequest, NextResponse } from "next/server";
import { SESSION_COOKIE, SESSION_MAX_AGE, safeError, upstream, readUser } from "@/lib/api";
import { hasSameOrigin } from "@/lib/security";

export async function POST(request: NextRequest) {
  if (!hasSameOrigin(request)) return NextResponse.json({ message: "Request origin could not be verified." }, { status: 403 });
  let body: unknown;
  try { body = await request.json(); } catch { return NextResponse.json({ message: "Enter valid account details." }, { status: 400 }); }
  let res: Response;
  try { res = await upstream("/auth/signup", { method: "POST", body: JSON.stringify(body) }); }
  catch { return NextResponse.json({ message: "The sign-up service is unavailable. Please try again shortly." }, { status: 503 }); }
  if (!res.ok) { const error = await safeError(res); return NextResponse.json({ message: error.message }, { status: error.status }); }
  const { access_token: token } = await res.json() as { access_token: string };
  const user = await readUser(token);
  if (!user) return NextResponse.json({ message: "Could not verify the new session. Please try again." }, { status: 502 });
  const response = NextResponse.json({ user }, { status: 201 });
  response.cookies.set(SESSION_COOKIE, token, { httpOnly: true, secure: process.env.NODE_ENV === "production", sameSite: "lax", path: "/", maxAge: SESSION_MAX_AGE });
  return response;
}
