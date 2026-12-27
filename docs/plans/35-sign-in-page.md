# Plan: the web side of sign-in (#35)

> Written on 2026-12-26 from `main` at d0dc9d0. No migration and no new package are needed.
>
> **Approved by the maintainer on 2026-12-26**, with all five suggested answers and two changes, worked in below:
>
> - **A.** PR 1 already shows "Sign-in didn't work. Try again." for any error code in the address. The exact messages come in PR 4. The code's text is never shown.
> - **B.** In PR 3, `prompt=select_account` is sent only to Google. Whether Auth0 accepts it isn't confirmed; it can be added once Auth0's own documentation says so.
>
> **Changed while building PR 1:** the review found that "You're still signed in", with its link, is needed as soon as a failed sign-in shows a message, so it moved from PR 4 to PR 1. The app also gives up on the session and the provider list after 10 seconds without an answer.
>
> **Changed while building PR 2:** reloading a page that Back brings from the browser's memory moved from PR 5 to PR 2, because it can show figures after a sign-out.
>
> **Added to PR 3** (approved 2026-12-27): signing out also deletes a session that the API refuses only because the sign-in settings changed.
>
> **Changed while building PR 5:** it became two PRs because of its size, #271 and the one that closes #253. Every start of the app, except one that it causes itself, tells the other tabs, not only a sign-in, because a sign-in can also end in a new tab. So does an unconfirmed sign-out. The others stay if the session is still there.
>
> **Issues:** #249 (PR 1), #250 (PR 2), #251 (PR 3), #252 (PR 4), #253 (PR 5). PR 6 closes #35.

## In short

- The app asks the API once, before it shows anything, whether this browser is signed in. If not, it shows the sign-in page and nothing else: no menu, no page, no request for data.
- When a session ends or someone signs out, the app hides everything and **reloads itself**. A reload empties the page's memory, so no figure, saved answer or token of the last person can remain.
- The work is at least 1,600 changed lines, not one pull request of 400. I propose **six pull requests**, one at a time.
- Three small API changes would help. They touch sign-in code, which #35 doesn't mention, so they needed your yes (question 2).

**One thing you will notice:** today `make dev` with the untouched `.env.example` shows the empty app. After PR 1 it shows "Sign-in isn't set up", because nobody can sign in there. `make mock` still opens the app without an account.

## What exists today

- The API side is finished: `GET /auth/providers`, `GET /auth/session`, `POST /auth/sign-out`, and the two addresses that the browser visits, `/auth/{provider}/sign-in` and its callback.
- After a sign-in the API always returns to `/`. After a failure it returns to `/sign-in?error=<code>`, where the web app shows "Page not found".
- The web app makes no API request yet. It has eight empty pages, one menu, and no query cache: TanStack Query is in our stack but isn't installed.

## How it works

### Who is signed in

A gate sits above the router. It sends `GET /api/v1/auth/session` once at start and shows one of these:

| Answer | What is shown |
| --- | --- |
| Not yet | "Loading…", without the menu |
| 200 | The app |
| 401 | The sign-in page |
| No connection, 5xx, or an answer that isn't a session | "finWorkHorse can't be reached", with Try again. An outage is never shown as "signed out" |

- **No redirect.** The sign-in page appears in place, and the address stays the page the person wanted. The plan for #34 said "going to `/sign-in` on a 401". This is simpler and does the same job: there is nothing to redirect, so there can't be several redirects or a loop. `/sign-in` still works as an address, because the API returns there after a failure.
- **No page exists before the answer.** Pages and their data requests start only after a 200. An unknown address also shows the sign-in page to someone who is signed out.
- **Already signed in, at `/sign-in`:** the app opens Overview. If the address has an error code, the page shows its message, "You're still signed in", and a link to Overview, because a failed sign-in leaves the old session alone.

### The sign-in page

```
finWorkHorse                                   Theme: ( ) Light ( ) Dark (•) System

  Sign in
  ┌────────────────────────────────────────────┐
  │ This account can't sign in here            │   only after a failure
  │ finWorkHorse is invite-only. …             │
  └────────────────────────────────────────────┘
  [ G  Sign in with Google ]

  You are signed out after 1 hour without use, and always after 12 hours.
```

- **One button per provider,** from `GET /auth/providers`. It is an ordinary link to `/api/v1/auth/{provider}/sign-in`, so the browser does the rest. "google" is shown as "Google"; a provider we have no name for is shown by its configured name.
- **The Google "G":** Google's [branding rules](https://developers.google.com/identity/branding-guidelines) ask for its unchanged logo on such a button, and an app must follow them to be verified. PR 1 uses Google's own light button, unchanged, in both themes.
- **No provider:** "Sign-in isn't set up. The person who runs this app has to turn on a sign-in provider." It names `AUTH_PROVIDERS` and `.env.example`, and no value.
- **The list can't be loaded:** "Sign-in can't be loaded", with Try again.

### The messages

The code is only looked up in this table (PR 4; until then every code gets the last line). The text from the address never reaches the page.

| Code | Title | Text |
| --- | --- | --- |
| `try_again` | Sign-in didn't finish | It may have taken more than 10 minutes, or been opened twice. Try again. |
| `cancelled` | Sign-in was cancelled | Nothing has changed. You can sign in when you're ready. |
| `not_allowed` | This account can't sign in here | finWorkHorse is invite-only. Use the account that was invited, and check that its email address is verified. Otherwise ask the person who runs this app. |
| `mfa_required` | A second sign-in step is needed | This app only accepts a sign-in with a second step. Turn it on in the account you sign in with, then try again. |
| `unavailable` | Sign-in isn't available right now | The sign-in provider or this app didn't answer as expected. Wait a minute, then try again. |
| Anything else | Sign-in didn't work | Try again. |

`not_allowed` covers both an address that isn't invited and one that isn't verified, because the API sends one code for both.

### Coming back to the page they wanted

The API always returns to `/`, so the web app has to remember the page itself.

- Pressing a sign-in button saves the current page and date range in `sessionStorage`: this tab only. A retry from `/sign-in` keeps what was saved before.
- After the sign-in, the app at `/` reads it once and deletes it.
- It is used only if the page is one of our eight areas and the range is one of our presets. Anything else opens Overview.
- **No open redirect:** no return address is put in a link or sent to the API, and the saved one is applied with `history.replaceState`, which browsers refuse for another site (checked for `//other.example`, `https://…` and `/\…`).
- After signing out, nothing is saved, so the next person starts at Overview. After a session that expired, another person in the same tab could land on, say, Risk for 3 months, with their own data.

### When a session ends

"End" always means the same steps: remove the app from the screen, then reload. The start check then decides what to show. I checked in Chrome that Back after such a reload asks the API again and shows the sign-in page.

| What happens | How the app notices | What it does |
| --- | --- | --- |
| A request gets a 401, or a 403 when changing data | It asks `GET /auth/session` once more. Requests that fail together share that one question | 401, or another session: end. Same session: the page shows its own error, so one faulty endpoint can't cause endless reloads. No answer: hide the app and show "can't be reached" |
| 1 hour without a request, or 12 hours in total | A clock in the page, counted from when the last successful request was sent. It also looks when the tab is shown again and after sleep | Hide everything and show "Your portfolio is hidden, because your session may have ended", with **Continue**, which reloads |
| Signing in or out in another tab | The tabs send each other "something changed" on a `BroadcastChannel`. It carries no token | Ask once; 401 or another session: end |
| A message was missed, for example by a sleeping tab | Asks again when the tab is shown | The same. If the API can't be reached, the page stays, and the clock still counts |
| Back to a page that the browser kept in memory | The browser's `pageshow` event | Reload |

- **Why Continue and not an automatic check:** every `GET /auth/session` makes the session good for another hour. Two forgotten tabs that check by themselves would keep each other signed in for 12 hours.
- **Another person signs in, in another tab:** both tabs share the cookie, so the old tab could show new figures next to old ones. That is why a tab compares the session's CSRF token with its own, in memory, and reloads when it differs.
- **TanStack Query** isn't needed yet, so #35 doesn't add it. When the first page with data does (#74), its cache is emptied by the same reload. The rule for that work: use the shared client in `web/src/api/client.ts`, and never save the cache to storage. I'd write that in `docs/architecture.md`.
- **Known limit:** what someone typed but didn't send is lost when the session ends. No page has a form yet.

### Signing out

- A **Sign out** button in the top bar, on every page.
- It sends `POST /auth/sign-out` with the CSRF token in `X-CSRF-Token`. The shared client adds that header to every request that changes data. The token is kept in a variable, never in storage, the address or a log.
- The app disappears at once, before the answer. Then:

| Answer | What happens |
| --- | --- |
| 204, or 401 (already ended) | Tell the other tabs, set the address to `/sign-in`, reload |
| 403: the token is out of date | Get a new token and try once more |
| Anything else, or no answer | A page says **"You may still be signed in.** The app couldn't confirm the sign-out." with Try again and "Back to the app". The figures stay hidden, because the person may be walking away |

- It ends our session, not the one at Google. On a shared computer the next person could still pick the same Google account. The sign-in page doesn't try to explain this; `docs/ux.md` will.

### The 2-Step Verification banner

Shown at the top of every page when `mfa_reported` is `false`, and never when it is `true`.

> **Protect your account with a second step.** Google didn't tell us whether you used 2-Step Verification. If you haven't turned it on, you can do that in your Google account. [Open Google's 2-Step Verification settings (new tab)] · [Hide for 30 days]

- The link is <https://myaccount.google.com/signinoptions/two-step-verification>, the address on [Google's help page](https://support.google.com/accounts/answer/185839).
- For a provider that we have no address for, it says to look in that account's security settings, without a link.
- It never says that the second step is off.
- Because Google sends us nothing while the app is in Testing, everyone who signs in with Google sees it, also people who already have a second step. That is why I'd let them hide it (question 3).

### Demo mode and screenshots

- **`make mock`:** its server always answers "signed in", with `mfa_reported: true`. So the app opens at once, without a banner. Sign out there only reloads the app. I'd leave that as it is.
- **CI's smoke test** looks for "Nothing to show yet" after `make dev`. PR 1 changes it: after `make dev` it expects "Sign-in isn't set up", and after `make mock` it expects "Nothing to show yet".
- **Screenshots** have no API, so the tests answer `/auth/session` and `/auth/providers` themselves. Each screen is four images (desktop and phone, light and dark).

| Screen | PR | |
| --- | --- | --- |
| `sign-in`, `sign-in-not-set-up`, `unreachable` | 1 | New, 12 images |
| `empty`, `not-found` | 2 | Changed, 8 images: the Sign out button |
| `sign-out-failed` | 2 | New, 4 images |
| `sign-in-refused` | 4 | New, 4 images |
| `paused` | 5 | New, 4 images |
| `banner` | 6 | New, 4 images |

### Keyboard, screen readers, themes, phones

- The pages outside the app use the same parts as the rest: `Page` (heading and document title), `ErrorState` (read out when it appears), `LoadingState`, the theme colours, and the theme switcher.
- When the screen is replaced under someone's cursor, focus moves to the new page's content.
- The buttons are real links and buttons, in reading order, with the visible focus ring. The banner is a labelled region and doesn't take focus or interrupt. After Hide, focus moves to the page.
- Links that open a new tab say so. At 375 pixels everything wraps; nothing scrolls sideways.

## API changes, all in PR 3

| Change | Why |
| --- | --- |
| `GET /auth/session` also gives `idle_seconds` (3600) and `seconds_left` (until the 12 hours are over) | The page can't know when a session started, so it couldn't hide an old screen in time. It also keeps both limits in one place, in the API |
| Every answer under `/api/v1` gets `Cache-Control: no-store` | Only the session answer has it today. Without it, a browser may keep portfolio answers on disk after a sign-out |
| The sign-in start asks Google for `prompt=select_account`, and no other provider (change B) | Someone refused with `not_allowed`, or a second person after a sign-out, must be able to choose another account. Google may otherwise go on with the one that is signed in. Not tried yet with the real Google: you would see it at your next sign-in |

They need the contract file, the demo server's copy, two names on the list of allowed whole numbers in `api/tests/test_openapi.py`, and docs. No new endpoint, no migration.

## Pull requests

Each starts from `main` after the one before it is merged and you say go. Each of the first five has its own issue under #31; the last one closes #35.

| PR | Branch | Contents | Code | Tests | Total, about |
| --- | --- | --- | --- | --- | --- |
| 1 | `e1/sign-in-page` | The gate, the sign-in page with its buttons, not set up, can't be reached, one message for any failure (change A), CI's smoke test, docs | 190 | 200 | 390 |
| 2 | `e1/sign-out-button` | Sign out, the CSRF header, a failed sign-out | 110 | 150 | 260 |
| 3 | `e1/session-times` | The three API changes | 50 | 80 | 130 |
| 4 | `e1/sign-in-messages` | The messages, "You're still signed in", returning to the wanted page | 130 | 170 | 300 |
| 5 | `e1/session-end` | Ending: 401, the clock, other tabs, Back | 140 | 220 | 360 |
| 6 | `e1/second-step-banner` | The banner | 70 | 100 | 170 |

- Images aren't counted.
- **These numbers may be too low.** The API side of sign-in was estimated at 1,200 lines and became about 3,000, because reviews found more cases. The web PRs so far were 350 to 530 lines each. If one passes about 450 lines, I stop and propose a split. PR 5 is the likeliest.
- **After PR 1** a person can sign in to the empty app, and after PR 2 also sign out. PRs 3 and 5 have to be merged before a page shows real data. No page does today.
- **Files:** new ones in `web/src/auth/` (`session.ts`, `SessionGate.tsx`, `SignInPage.tsx`, `providers.ts`, `MfaBanner.tsx`, `returnTo.ts`, `reload.ts`) and `web/src/layout/Standalone.tsx`. Changed: `App.tsx`, `main.tsx`, `api/client.ts`, `layout/AppShell.tsx`, `visual/`, `.github/workflows/ci.yml`. `routes.tsx` stays as it is. Nothing in `analytics/`, `api/lots/` or `docs/data-model.md`, so #61 isn't touched.
- **Docs:** a "Signing in" part in `docs/ux.md`; "Sign-in sessions" in `docs/architecture.md`; a dated note in ADR-0007 for the banner and `select_account`; the `make dev` line in `AGENTS.md`.

## Tests, written first

**PR 1**
- shows no menu and no page until the API has answered
- shows the sign-in page to someone who isn't signed in, at each of the eight areas and at an unknown address
- sends no request for data while signed out
- opens the app for someone who is signed in
- offers one link per provider, to its own sign-in address
- says that sign-in isn't set up when there is no provider
- says that the app can't be reached, not signed out, after: no connection, 502, 503, a web page instead of JSON
- tries again when asked, and opens the app once the API answers
- says "Sign-in didn't work. Try again." for any error code, and never shows the code's text

**PR 2**
- sends the CSRF token with POST, PUT, PATCH and DELETE, and not with GET
- hides the app before the sign-out is answered, then reloads at `/sign-in`
- treats a 401 as signed out
- gets a new token after a 403 and tries once, not twice
- says "You may still be signed in" after 503 and after no connection, and keeps the figures hidden
- writes no token to local or session storage, the address or the console: this one runs through sign-in, a request, a failed sign-out and a sign-out, and grows with PRs 4 to 6

**PR 3**
- the session answer gives both times; `seconds_left` goes down and never below 0
- every route under `/api/v1` answers with `no-store`, also when it refuses
- the sign-in address has `prompt=select_account` for Google, and not for another provider
- the demo server's contract still matches

**PR 4**
- one message for each of the five codes
- shows the general message for an unknown, empty, repeated or script-like code, and never its text
- offers the way back when a sign-in failed but the old session is still there
- returns to the wanted page and date range, once
- opens Overview for a saved address that is another site, an unknown page or broken

**PR 5**
- several requests that get a 401 together cause one check and one reload
- a 401 from one endpoint while the session is fine doesn't reload
- hides everything after an hour without a request, and sends nothing until Continue
- a successful request starts the hour again; a failed one doesn't
- hides everything when the 12 hours are over, even in use
- hides at once when the tab wakes up after the time
- a sign-out in another tab ends this one; so does another person's sign-in
- a page from the browser's memory reloads
- no text of the old session is in the document after each kind of ending

**PR 6**
- shows the banner with Google's link when `mfa_reported` is false, and not when it is true
- shows the banner without a link for a provider we have no address for
- never says that the second step is off
- stays hidden for 30 days, then comes back; also works when storage is blocked

**By hand, before each PR:** the flow in Chrome and Firefox by keyboard, with a separate test stack on other ports and its own made-up `.env`, never your running app, database or `.env`. **By you, after PRs 1, 3 and 5:** one real sign-in with Google, because only you have the account.

## Ways I looked at

| | For | Against |
| --- | --- | --- |
| **A gate above the router, and a reload at every ending (my pick)** | Nothing loads before the answer. One way to end that also covers libraries we add later. The router and its tests stay as they are | A reload takes a moment, and unsent input is lost |
| A `/sign-in` page in the router, with redirects, and clearing the state in code | No reload | Every cache and variable must be cleared by hand, now and later. One that is forgotten shows a person someone else's figures. The menu is part of every page today, so the routes would be rebuilt |
| Each page handles its own 401 | No shared part | The same code on every page, and several redirects at once |

## Left out

Rate limits (#92), passkeys (#245), account settings, sign-up, signing out at Google itself, TanStack Query (the first page with data), and automated accessibility checks (#94).

## Questions, with my suggested answers (all approved)

1. **Six pull requests instead of one?** Suggested: yes, in the order above, with an issue under #31 for each of the first five.
2. **May I make the three API changes, in a PR of their own (PR 3)?** Suggested: yes to all three. Without the first, an unattended page could keep showing figures after the session has ended. The other two could wait for #92, but they are a few lines each.
3. **Can the banner be hidden, and for how long?** Suggested: yes, for 30 days in that browser. Only the date is saved. The drawback: on a shared browser, a second person wouldn't see it during those days. The other choices are "until the next sign-in", which for most people means every day, and "never".
4. **After signing in, back to the page they wanted?** Suggested: yes, limited to our eight pages and the date range, as described above. The plan for #34 already gave this to #35. The simpler choice is always Overview, about 110 lines less.
5. **After an hour without use, hide the figures and show Continue?** Suggested: yes. The other choice is to leave them on the screen until the next click, but then someone who walks past can still read them.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
