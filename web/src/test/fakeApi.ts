import { vi } from "vitest";

export const SESSION = "/api/v1/auth/session";
export const PROVIDERS = "/api/v1/auth/providers";
export const SIGN_OUT = "/api/v1/auth/sign-out";
export const SESSION_INFO = {
  provider: "google", amr: [], mfa_reported: false, csrf_token: "csrf-1", idle_seconds: 3600, seconds_left: 43200,
};

export const MARK = "X-Session-Mark";

export type Answer = () => Response | Promise<Response>;

/** Adds the mark of the app's own session, unless the answer brings one. "none" stands for no mark. */
function mark(response: Response) {
  if (!response.headers.has(MARK)) response.headers.set(MARK, "mark-1");
  if (response.headers.get(MARK) === "none") response.headers.delete(MARK);
  return response;
}

/** Answers the app's requests by path, fails any other, and returns the paths asked for so far. */
export function fakeApi(answers: Record<string, Answer>) {
  const asked: string[] = [];
  vi.mocked(fetch).mockImplementation((request) => {
    const { pathname } = new URL((request as Request).url);
    asked.push(pathname);
    const answer = answers[pathname];
    return answer ? Promise.resolve(answer()).then(mark) : Promise.reject(new Error(`No answer for ${pathname}`));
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
