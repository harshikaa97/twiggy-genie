import { NextResponse } from "next/server";
import { safeError, sessionToken, upstream } from "@/lib/api";

export async function GET() {
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Please sign in." }, { status: 401 });
  try {
    const res = await upstream("/cart", {}, token);
    if (!res.ok) { const error = await safeError(res); return NextResponse.json({ message: error.message }, { status: error.status }); }
    return NextResponse.json(await res.json());
  } catch { return NextResponse.json({ message: "Cart service is unavailable." }, { status: 503 }); }
}
