import { cookies } from "next/headers";

export const SESSION_COOKIE = "twiggy_session";
export const SESSION_MAX_AGE = 30 * 60;
const apiBase = () => (process.env.COMMERCE_API_BASE_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");

export type ApiError = { message: string; status: number; code?: string };
export type Profile = {
  name: string; city: "Bengaluru" | "Chennai" | "Delhi" | "Hyderabad" | "Mumbai" | "Pune";
  diet: "veg" | "jain" | "eggetarian" | "nonveg"; allergens: string[];
  default_budget: string; address: string | null; latitude: number | null; longitude: number | null;
};
export type User = { id: string; email: string };

export async function upstream(path: string, init: RequestInit = {}, token?: string) {
  return fetch(`${apiBase()}/api${path}`, {
    ...init, cache: "no-store", redirect: "manual",
    headers: { ...(init.body ? { "Content-Type": "application/json" } : {}), ...(token ? { Authorization: `Bearer ${token}` } : {}), ...init.headers },
    signal: AbortSignal.timeout(10_000),
  });
}

export async function sessionToken() {
  return (await cookies()).get(SESSION_COOKIE)?.value;
}

export async function readUser(token: string): Promise<User | null> {
  try {
    const res = await upstream("/auth/me", {}, token);
    return res.ok ? (await res.json() as User) : null;
  } catch { return null; }
}

export async function safeError(res: Response): Promise<ApiError> {
  let message = "Something went wrong. Please try again.";
  let code: string | undefined;
  try {
    const body = await res.json() as { detail?: unknown; error?: { code?: string; message?: string } };
    if (typeof body.detail === "string") message = body.detail;
    else if (Array.isArray(body.detail)) message = "Please check the information and try again.";
    if (body.error?.message) message = body.error.message;
    code = body.error?.code;
  } catch { /* keep generic message */ }
  if (res.status === 401) message = "Your session has expired. Please sign in again.";
  if (res.status >= 500) message = "The Genie service is having trouble. Please try again shortly.";
  return { message, status: res.status, code };
}
