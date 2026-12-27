import { NextRequest, NextResponse } from "next/server";
import { safeError, sessionToken, upstream } from "@/lib/api";
import { hasSameOrigin } from "@/lib/security";

export async function GET() {
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Please sign in." }, { status: 401 });
  try {
    const res = await upstream("/profile", {}, token);
    if (!res.ok) { const error = await safeError(res); return NextResponse.json({ message: error.message }, { status: error.status }); }
    return NextResponse.json(await res.json());
  } catch { return NextResponse.json({ message: "Profile service is unavailable." }, { status: 503 }); }
}

export async function PATCH(request: NextRequest) {
  if (!hasSameOrigin(request)) return NextResponse.json({ message: "Request origin could not be verified." }, { status: 403 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ message: "Your session has expired. Please sign in again." }, { status: 401 });
  let body: Record<string, unknown>;
  try { body = await request.json() as Record<string, unknown>; } catch { return NextResponse.json({ message: "Enter valid profile information." }, { status: 400 }); }
  try {
    if ("diet" in body || "allergens" in body) {
      const currentResponse = await upstream("/profile", {}, token);
      if (!currentResponse.ok) { const error = await safeError(currentResponse); return NextResponse.json({ message: error.message }, { status: error.status }); }
      const current = await currentResponse.json() as { diet: string; allergens: string[] };
      const strictness: Record<string, number> = { jain: 0, veg: 1, eggetarian: 2, nonveg: 3 };
      if (typeof body.diet === "string" && (strictness[body.diet] === undefined || strictness[body.diet] > strictness[current.diet])) {
        return NextResponse.json({ message: "Relaxing a dietary restriction requires trusted confirmation, which is unavailable in this milestone." }, { status: 403 });
      }
      const requestedAllergens = body.allergens;
      if (requestedAllergens !== undefined && (!Array.isArray(requestedAllergens) || current.allergens.some(allergen => !requestedAllergens.includes(allergen)))) {
        return NextResponse.json({ message: "Removing an allergen requires trusted confirmation, which is unavailable in this milestone." }, { status: 403 });
      }
    }
    const res = await upstream("/profile", { method: "PATCH", body: JSON.stringify(body) }, token);
    if (!res.ok) { const error = await safeError(res); return NextResponse.json({ message: error.message }, { status: error.status }); }
    return NextResponse.json(await res.json());
  } catch { return NextResponse.json({ message: "Profile service is unavailable." }, { status: 503 }); }
}
