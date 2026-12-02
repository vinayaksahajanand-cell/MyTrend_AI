import { MytrendClient, MytrendApiError, describeError } from "./api/mytrend_client.ts";
import { getToken, signOut } from "./auth.ts";

export const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || "http://localhost:8787";
/** "mock" (default): the API simulates generation. Set VITE_GENERATION_MODE=real once the API is connected to the GPU worker; it only changes wording, never behaviour. */
export const MOCK_MODE = ((import.meta.env.VITE_GENERATION_MODE as string | undefined) || "mock") !== "real";
export const api =new MytrendClient({ baseUrl: API_BASE, getToken });

/** Turns any error into a message for the screen. A rejected or expired token signs the user out (the login screen then appears). */
export function explain(e: unknown): { message: string; action: ReturnType<typeof describeError>["action"]; requestId: string | null } {
  const d = describeError(e);
  if (d.action === "sign_in") signOut();
  return d;
}
export { MytrendApiError };
