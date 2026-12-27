import { beforeEach, describe, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ sessionToken: vi.fn(), upstream: vi.fn() }));
vi.mock("@/lib/api", () => ({ sessionToken: mocks.sessionToken, upstream: mocks.upstream, safeError: vi.fn(async () => ({ message: "safe error", code: "safe" })) }));
import { POST } from "@/app/api/checkout/confirm/route";

const request = (body: unknown) => new Request("http://localhost:3000/api/checkout/confirm", { method: "POST", headers: { origin: "http://localhost:3000", host: "localhost:3000", "content-type": "application/json" }, body: JSON.stringify(body) });
describe("trusted checkout confirmation", () => {
  beforeEach(() => { mocks.sessionToken.mockReset(); mocks.upstream.mockReset(); mocks.sessionToken.mockResolvedValue("session"); });
  it("requires a valid explicit preview confirmation and never returns the token", async () => {
    mocks.upstream.mockResolvedValue(new Response(JSON.stringify({ status: "confirmed", next_stage: null, expires_at: "2027-01-01T00:00:00Z", confirmation_token: "private-confirmation-token" }), { status: 200 }));
    const response = await POST(request({ preview_id: "11111111-1111-4111-8111-111111111111", stage: "ordinary" }));
    expect(response.status).toBe(200);
    expect(JSON.stringify(await response.json())).not.toContain("private-confirmation-token");
    expect(response.headers.get("set-cookie")).toContain("HttpOnly");
  });
  it("rejects malformed confirmation input before calling Commerce", async () => {
    const response = await POST(request({ preview_id: "not-a-uuid", stage: "ordinary" }));
    expect(response.status).toBe(400);
    expect(mocks.upstream).not.toHaveBeenCalled();
  });
});
