import { NextResponse } from "next/server";
import { safeError, sessionToken, upstream } from "@/lib/api";

export async function GET(request: Request) {
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Your session has expired." }, { status: 401 });
  const query = new URL(request.url).searchParams.toString();
  try {
    const response = await upstream(`/orders${query ? `?${query}` : ""}`, {}, token);
    if (!response.ok) { const error = await safeError(response); return NextResponse.json({ message: error.message, code: error.code }, { status: error.status }); }
    return NextResponse.json(await response.json());
  } catch { return NextResponse.json({ message: "Order history is unavailable." }, { status: 503 }); }
}
