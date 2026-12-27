import { describe, expect, it } from "vitest";
import { NextRequest } from "next/server";
import { hasSameOrigin } from "@/lib/security";

const production = { NODE_ENV: "production", APP_ENV: "production", APP_ORIGIN: "https://genie.example.com" } as NodeJS.ProcessEnv;

describe("same-origin validation", () => {
  it("allows an authenticated read-only request without Origin", () => {
    const request = new NextRequest("https://genie.example.com/api/chat");
    expect(hasSameOrigin(request, { allowMissingOrigin: true, env: production })).toBe(true);
  });

  it("accepts the explicitly configured production origin", () => {
    const request = new NextRequest("https://internal.render.local/api/chat", { headers: { origin: "https://genie.example.com" } });
    expect(hasSameOrigin(request, { env: production })).toBe(true);
  });

  it("rejects malicious origins and ignores spoofed forwarded headers", () => {
    const request = new NextRequest("https://internal.render.local/api/chat", {
      headers: {
        origin: "https://attacker.example.com",
        "x-forwarded-host": "genie.example.com",
        "x-forwarded-proto": "https",
      },
    });
    expect(hasSameOrigin(request, { env: production })).toBe(false);
  });

  it("rejects production requests when APP_ORIGIN is not configured", () => {
    const request = new NextRequest("https://genie.example.com/api/chat", { headers: { origin: "https://genie.example.com" } });
    expect(hasSameOrigin(request, { env: { NODE_ENV: "production", APP_ENV: "production" } as NodeJS.ProcessEnv })).toBe(false);
  });
});
