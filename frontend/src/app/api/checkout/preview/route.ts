import { NextResponse } from "next/server";
import { hasSameOrigin } from "@/lib/security";
import { sessionToken, upstream, safeError } from "@/lib/api";

export async function POST(request: Request) {
  if (!hasSameOrigin(request as never)) return NextResponse.json({ message: "Request origin could not be verified." }, { status: 403 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Your session has expired." }, { status: 401 });
  try {
    const response = await upstream("/orders/preview", { method: "POST" }, token);
    if (!response.ok) { const error = await safeError(response); return NextResponse.json({ message: error.message, code: error.code }, { status: error.status }); }
    return NextResponse.json(await response.json());
  } catch { return NextResponse.json({ message: "Checkout preview is unavailable." }, { status: 503 }); }
}
