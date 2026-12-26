import { redirect } from "next/navigation";
import { GenieShell } from "@/components/genie-shell";
import { readUser, sessionToken } from "@/lib/api";

export default async function ProtectedLayout({ children }: { children: React.ReactNode }) {
  const token = await sessionToken();
  const user = token ? await readUser(token) : null;
  if (!user) redirect("/login");
  return <GenieShell user={user}>{children}</GenieShell>;
}
