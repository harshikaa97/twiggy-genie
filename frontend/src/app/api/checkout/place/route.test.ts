import { beforeEach, describe, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ sessionToken: vi.fn(), upstream: vi.fn(), cookies: vi.fn() }));
vi.mock("@/lib/api", () => ({ sessionToken: mocks.sessionToken, upstream: mocks.upstream, safeError: vi.fn(async () => ({ message: "safe error", code: "safe" })) }));
vi.mock("next/headers", () => ({ cookies: mocks.cookies }));
import { POST } from "@/app/api/checkout/place/route";

const request = () => new Request("http://localhost:3000/api/checkout/place", { method: "POST", headers: { origin: "http://localhost:3000", host: "localhost:3000" } });
describe("trusted checkout placement", () => {
  beforeEach(() => { mocks.sessionToken.mockReset(); mocks.upstream.mockReset(); mocks.cookies.mockReset(); mocks.sessionToken.mockResolvedValue("session"); });
  it("cannot place without a server-held confirmation", async () => {
    mocks.cookies.mockResolvedValue({ get: vi.fn(() => undefined) });
    const response = await POST(request());
    expect(response.status).toBe(409);
    expect(mocks.upstream).not.toHaveBeenCalled();
  });
  it("forwards placement only with the server-held token and clears it after success", async () => {
    const get = vi.fn(() => ({ value: "private-confirmation-token" }));
    mocks.cookies.mockResolvedValue({ get });
    mocks.upstream.mockResolvedValue(new Response(JSON.stringify({ order_id: "22222222-2222-4222-8222-222222222222", restaurant_id: "R1", status: "PLACED", total: "300.00", currency: "INR" }), { status: 201 }));
    const response = await POST(request());
    expect(response.status).toBe(200);
    expect(JSON.stringify(await response.json())).not.toContain("private-confirmation-token");
    expect(mocks.upstream).toHaveBeenCalledWith("/orders", { method: "POST", body: JSON.stringify({ confirmation_token: "private-confirmation-token" }) }, "session");
    expect(response.headers.get("set-cookie")).toContain("Max-Age=0");
  });
});
