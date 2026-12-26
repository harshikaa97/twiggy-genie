import { NextResponse } from "next/server";
import { readUser, sessionToken } from "@/lib/api";

export async function GET() {
  const token = await sessionToken();
  if (!token) return NextResponse.json({ user: null }, { status: 401 });
  const user = await readUser(token);
  if (!user) {
    const response = NextResponse.json({ user: null }, { status: 401 });
    response.cookies.delete("twiggy_session");
    return response;
  }
  return NextResponse.json({ user });
}
