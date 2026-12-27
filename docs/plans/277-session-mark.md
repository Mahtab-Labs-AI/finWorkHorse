# Plan: never show another person's data in an old tab (#277)

**Goal:** when another person signs in, a tab that is still open from before never gets that person's data: not the figures, not an error text, not in a cache.

**Status:** approved by the maintainer on 2026-12-27, with yes to both questions. The split into two PRs was approved the same day, because the tests made it larger than estimated. Written against `main` at 99e53ef.

## Summary

- **Each answer names its session.** The API adds a header, `X-Session-Mark`, to every answer under `/api/v1` when the request carried a session cookie.
- **The page compares it** with the mark of the session that it started with, in the one function that sends all requests, before anything reads the answer.
- **Another mark:** the page never gets the answer, everything is hidden at once, and the app restarts.
- **No migration, no change to stored sessions, nobody is signed out, no new package, and the contract file stays as it is.**
- **Two PRs:** first the API names the session, then the page refuses answers for another one.
- **Two questions,** at the end, both answered with yes. #277 was adjusted to match.

## The gap today

All tabs share the cookie. After person B signs in, an old tab of person A sends B's cookie with its next request. The API answers correctly with B's data, and the page shows it next to A's figures. Messages between the tabs (#274) end the old tab within a second, but until then, or where messages don't work, nothing stops this.

## The mark

**What it is:** `HMAC-SHA256(key = the cookie's value, message = a fixed label)`, as text. The API calculates it from the cookie of the very request that it answers.

- **Always true.** The answer's data and its mark come from the same cookie, however long the answer takes and whatever happens in the browser meanwhile.
- **Not stored,** in Redis or anywhere else. Sessions that exist before the change get their mark at the next request. Different versions of the API calculate the same one.
- **It can't be turned back.** The cookie is 32 random bytes, so nobody can find it by trying. The label makes the mark differ from the key under which Redis keeps the session, which is also a hash of the cookie.
- **Safe for a page to read.** The API never accepts it for anything. Other websites can't read our answers. A harmful script inside our page could already read the answers themselves.
- **Not logged** by the API: it logs no headers. The page keeps it only in a variable.

**Why not something that exists?**

| | Why not |
| --- | --- |
| The cookie | It is the key to the account. It is `HttpOnly` so that no page can read it |
| The CSRF token | It allows changes. In every answer it would end up in saved network logs and proxies |
| The user ID | It names the person, and stays the same for years |
| A random value stored with the session, as the issue says | It works, but sessions from before the change don't have one, and stored sessions with another field are refused, also by an older server during a deploy: people would be signed out. And the API must read Redis to know it, so a 404, a crash or an outage of Redis couldn't be named |

## Which answers have it

The class that adds `Cache-Control: no-store` to every answer (`api/no_store.py`) adds the mark too. It is the outermost layer, so no route can forget it. I tried this in a throwaway script: 200, 307, 404, 405, 422, 500 after a crash, and 503 all had the mark.

| Answer | Mark |
| --- | --- |
| Any status from our API, if the request had the cookie: also 401 (expired session), 403, 404, 422, 500, 501, 503 | Yes. It says which cookie was sent, not that the session is still valid |
| 401 because there was no cookie, for example after a sign-out | No |
| From a proxy: 502, 504, an error page | No |
| From a cache that ignores `no-store` | The mark of the session it was saved for. An older session's answer is refused |

## Where the page compares it

In `createApiClient` (`web/src/api/client.ts`), around `fetch` itself. That runs before every middleware, before the body is read, and so before any cache such as TanStack Query's can get it.

- **The page's own mark** comes from the answer to `GET /auth/session` that opens the app. It is set once per page load and never replaced. No request for data can exist before that.
- **No page can forget it:** a lint rule refuses `fetch`, `XMLHttpRequest`, `EventSource`, `WebSocket`, `sendBeacon` and `openapi-fetch` outside this file.
- **Not checked:** the requests under `/api/v1/auth/`, which hold no portfolio data. The session check compares the mark itself, in place of the CSRF token as today.

| The answer to a request for data | The page gets | The app |
| --- | --- | --- |
| Our mark | The answer | Goes on. A 401 or 403 is handled as today |
| **Another mark** | A fixed error text, never the answer | Hides everything at once, then asks once who is signed in. Another session, or nobody: restarts. The same session, or no answer: "finWorkHorse can't be reached", with Try again |
| **No mark** | A fixed error text, never the answer | Asks once who is signed in. The same session: the figures stay. Another session, or nobody: hides and restarts. No answer: the figures stay, and the check is made up for at the next answer with data. Only after a 401 does the app also hide when there is no answer, as today (question 2) |

## Requests at the moment of the change

- **Sent before the change, answered after it:** the request carried A's cookie, so the answer holds A's data and A's mark, or it is a 401. It never holds B's data.
- **Sent after the change by A's tab:** it carries B's cookie, so it has B's mark and is refused by the page.
- **A change to data sent by A's tab after the change:** the API already refuses it today. The request carries B's cookie with A's CSRF token, so it gets a 403 before the route runs, and nothing is changed. New is only that the page doesn't show that 403, and hides at once.
- **Signing out from A's tab** still signs B out, as decided for #250. That isn't changed here.

**What remains:** A's *own* figures can stay on the screen until A's tab hears of the change or is used. Where messages between tabs don't work, that is until someone uses the tab or shows it again. B's data never appears there.

## Why it can't restart endlessly

- **The app restarts only if `GET /auth/session` itself names another session or nobody.** The new page then starts with exactly that session, so the reason is gone.
- **A cache or a proxy that keeps sending a wrong mark or none** never causes a restart: the session check says "the same", and the person sees an error with Try again.
- **An older API, or a proxy that removes the header:** the session check at the start has no mark either. The app then doesn't open, and says "finWorkHorse can't be reached", with Try again. It never restarts by itself. So a deploy must update the API before the web app, or both together. `docs/architecture.md` will say so.
- **Asking doesn't keep a forgotten session alive.** It happens only after a request for data, and pages send those only because of something that a person did (the rule in `docs/architecture.md`).

## The contract

`openapi.json` doesn't change. The header is on every answer, like `no-store`, which isn't in the contract either, and pages never use it themselves. It is described in `docs/architecture.md`.

The demo server (`make mock`) has no sessions, so it sends one fixed mark. The screenshot tests do the same.

## Tests, written first

| Test | The error it catches |
| --- | --- |
| Calls every route of the app, signed in: each one that isn't on the short public list has the session's mark, exactly once | A route added later without it, also one outside `/api/v1` |
| 200, 307, 404, 405, 422, 500 and 503 in a small app, and Redis down | The mark only on successful answers |
| Two sessions of the same person have different marks. A mark contains neither the cookie, the CSRF token, the user ID nor the Redis key, and isn't accepted as a cookie or CSRF token | A value that gives something away |
| A session stored before the change works and has a mark | People signed out by the deploy |
| No cookie: no mark. The mark is in no log line, also after a crash | |
| Page: 200, 403, 404, 422 and 500 with another mark: no part of the text reaches the caller, and the app is hidden before the caller gets its error | Comparing too late, or only successful answers |
| Page: the same without a mark: fixed text and one check. The app stays if the session is the same. In an outage, with a 502 for the data and for the check, it stays too, and asks again at the next answer with data | An outage that hides the app |
| Page: an answer sent before the change and received after it is shown; one sent after it isn't | Comparing with the wrong session |
| Page: the data always has another mark, or none, while the session is the same: no restart, exactly one check per answer | Endless restarts |
| Page: a session answer without a mark at the start: the app doesn't open and doesn't restart | An older API or a proxy |
| Page: all of it without `BroadcastChannel` | Relying on the messages |
| Lint: a file with `fetch` outside the client is refused | A page that goes around the check |

**In real browsers,** Chromium and Firefox, with the real API on a test stack of my own: two people, an old tab with messages between tabs switched off, then a request for data. The endpoints for data still answer 501, so I check that B's 501 doesn't reach the page, and use a stand-in answer for figures.

## Size and files

| | Code | Tests |
| --- | --- | --- |
| API: `api/no_store.py`, `api/auth/session.py`, demo server | 25 | 70 |
| Web: `client.ts`, `auth/api.ts`, `useSessionEnd.ts`, `SessionGate.tsx`, `eslint.config.js` | 65 | 135 |
| Docs: `docs/architecture.md` (the limit is removed) | 15 | |

**It became 512 lines, so it is split:**

| PR | Contents | Lines, about |
| --- | --- | --- |
| 1 | The API names the session in every answer; the demo server; their tests. Nothing visible changes, because the web app ignores the header | 215 |
| 2 | The page refuses an answer for another session; the lint rule; the limit in `docs/architecture.md` is removed. Only after PR 1, because the app doesn't open without the header | 320 |

The table above is the first estimate. Nothing in `analytics/` or `api/lots/`, and no screenshot should change.

## Other ways I looked at

| | For | Against |
| --- | --- | --- |
| **The API names the session, the page compares (suggested)** | Also covers caches, proxies and a route that forgets something | B's answer travels to B's own browser before it is thrown away |
| The page sends the CSRF token with reads too, and the API refuses a wrong one | A few lines, and the data never leaves the API | Doesn't cover caches and proxies, and an API that doesn't check goes unnoticed. The issue asks for the mark in the answers |
| Ask who is signed in before every request | No new header | Twice the requests, and the person can still change in between |

## Limits

- **A download by an ordinary link,** or an image from the API, isn't sent by our client, so nothing would compare it. There is none today. The rules for pages in `docs/architecture.md` will say that downloads go through the client.
- **Someone with full control of the browser,** such as an extension, isn't stopped by this.

## Questions, with my suggested answers (both approved)

1. **May the value be calculated from the session's cookie, instead of being a random value of its own?** Suggested: yes. It is just as impossible to guess or to turn back. Nobody is signed out by the change, and even a crash or an outage can be named.
2. **An answer without the value: may the figures stay on the screen if the same person is still signed in?** Suggested: yes. The page never gets such an answer, but the tab asks who is signed in before it hides anything. The issue says to treat it like an answer for another session. Then a short outage, when a proxy answers in place of our API, would hide the whole app and lose what someone is typing. An answer with *another* value always hides everything at once.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
