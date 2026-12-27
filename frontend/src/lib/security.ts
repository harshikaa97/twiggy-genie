import type { NextRequest } from "next/server";

type OriginOptions = { allowMissingOrigin?: boolean; env?: NodeJS.ProcessEnv };

function configuredOrigin(env: NodeJS.ProcessEnv): string | undefined {
  const raw = env.APP_ORIGIN?.trim();
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    const production = env.NODE_ENV === "production" || env.APP_ENV === "production";
    if (!url.hostname || (production ? url.protocol !== "https:" : !["http:", "https:"].includes(url.protocol)) || url.username || url.password || (url.pathname !== "/" && url.pathname !== "") || url.search || url.hash) return undefined;
    return url.origin;
  } catch {
    return undefined;
  }
}

export function hasSameOrigin(request: NextRequest, options: OriginOptions = {}): boolean {
  const origin = request.headers.get("origin");
  if (!origin) return options.allowMissingOrigin === true;
  try {
    const env = options.env ?? process.env;
    const production = env.NODE_ENV === "production" || env.APP_ENV === "production";
    const expected = configuredOrigin(env) ?? (production ? undefined : new URL(request.url).origin);
    if (!expected) return false;
    return new URL(origin).origin === expected;
  }
  catch { return false; }
}
