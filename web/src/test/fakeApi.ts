import { vi } from "vitest";

export const SESSION = "/api/v1/auth/session";
export const PROVIDERS = "/api/v1/auth/providers";
export const SIGN_OUT = "/api/v1/auth/sign-out";
export const SESSION_INFO = {
  provider: "google", amr: [], mfa_reported: false, csrf_token: "csrf-1", idle_seconds: 3600, seconds_left: 43200,
};

export type Answer = () => Response | Promise<Response>;

/** Answers the app's requests by path, fails any other, and returns the paths asked for so far. */
export function fakeApi(answers: Record<string, Answer>) {
  const asked: string[] = [];
  vi.mocked(fetch).mockImplementation((request) => {
    const { pathname } = new URL((request as Request).url);
    asked.push(pathname);
    const answer = answers[pathname];
    return answer ? Promise.resolve(answer()) : Promise.reject(new Error(`No answer for ${pathname}`));
  });
  return asked;
}

export const signedIn: Answer = () => Response.json(SESSION_INFO);
export const signedOut: Answer = () => Response.json({ detail: "Not signed in" }, { status: 401 });
export const silence: Answer = () => new Promise(() => undefined);
export const providers =
  (...names: string[]): Answer =>
  () =>
    Response.json({ providers: names });
