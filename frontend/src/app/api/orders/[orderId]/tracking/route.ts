import { NextResponse } from "next/server";
import { safeError, sessionToken, upstream } from "@/lib/api";

export async function GET(_request: Request, context: { params: Promise<{ orderId: string }> }) {
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Your session has expired." }, { status: 401 });
  const { orderId } = await context.params;
  try {
    const response = await upstream(`/orders/${encodeURIComponent(orderId)}/tracking`, {}, token);
    if (!response.ok) { const error = await safeError(response); return NextResponse.json({ message: error.message, code: error.code }, { status: error.status }); }
    return NextResponse.json(await response.json());
  } catch { return NextResponse.json({ message: "Order tracking is temporarily unavailable." }, { status: 503 }); }
}
