# Plan: audit log, encryption helper and log redaction (#48)

**Goal:** a log that the app can add to but never change, a helper that encrypts each user's broker tokens and AI keys, and logs that hide secrets.

**Status:** approved by the maintainer on 2026-12-26, with the suggested answer to all seven questions and two changes:

1. Only PR 1 starts now, as issue #236. PRs 2 to 4 get their issues when the maintainer says so.
2. The exception for the list of actions (question 2) is also recorded in ADR-0009, at rule 7.

Also asked for PR 1: tests that `entity_id` never shows another user's entry, that one transaction can write many entries, and that an entry over the size limit undoes the change with it. The plan was written against `main` at 10d81a2.

## Summary

- **Four small PRs, one migration.** Only PR 1 has the migration (0014). It can start now, because it doesn't touch `api/auth/` or `api/main.py`. The other three wait for #213.
- **The app can add and read log rows, never change or delete them.** The database enforces this through `fwh_app`'s rights.
- **An entry holds ids, dates, codes and money as text.** The one function that writes entries refuses anything else.
- **Encryption is AES-256-GCM** with a key from the environment. Each secret only decrypts for its own user and row.
- **Redaction works on the finished log text,** so it also covers uvicorn's lines and exception tracebacks.

| PR | What | Migration | Estimated lines | Starts |
| --- | --- | --- | --- | --- |
| 1 | `audit_log` table and the function that writes to it (#236) | **0014**, label `schema-change` | 340 | Merged in #237 |
| 2 | Log redaction (#239) | No | 250 | Now |
| 3 | Encryption helper, `.env.example` | No | 300 | After #213, when the maintainer says so |
| 4 | Log each sign-in | No | 90 | After PR 1 and #213, when the maintainer says so |

PRs 2 and 3 each add a line to the startup code in `api/main.py`, which #213 also changes. That is why they wait. #202 needs only PR 1.

## PR 1: the audit log

### Table (migration 0014)

| Column | Type | Set by |
| --- | --- | --- |
| `id` | `uuid`, default `public.uuidv7()` | Database only |
| `user_id` | `uuid NOT NULL`, references `users.id`, no action on delete | App |
| `action` | `text NOT NULL` | App |
| `entity` | `text NOT NULL`: the kind of thing, such as `account` | App |
| `entity_id` | `uuid NOT NULL`: which one. **No foreign key** | App |
| `before`, `after` | `jsonb`, null when there was nothing before or after | App |
| `at` | `timestamptz NOT NULL DEFAULT clock_timestamp()`: when the entry was written | Database only |

- **Checks:** `action` and `entity` match `^[a-z][a-z_]{0,49}$`. `before` and `after` are JSON objects of at most 4,096 bytes, and at least one is present.
- **Index:** (`user_id`, `entity_id`, `at`), to read one account's history. It replaces the usual index on `user_id` alone.
- **Compared with `docs/data-model.md`:** `entity_id` is new. The doc's columns don't say which account or import an entry is about.

**Why `entity_id` has no foreign key:** the log must outlive what it describes. I tested the alternative on PostgreSQL 16: with a cascading key, the app deleted log rows by deleting their account, although it had no right to delete from the log.

### Who can do what

| | Read | Add | Change or delete |
| --- | --- | --- | --- |
| A user, through the app (`fwh_app`) | Own rows | Own rows | **No.** The right isn't granted |
| Another user | No | No | No |
| `fwh_owner` (migrations) and the superuser | Yes | Yes | Yes |

- Row-level security is on and forced, through the existing `enable_tenant_rls` helper, with one `tenant_isolation` policy.
- `fwh_app` gets `SELECT`, plus `INSERT` on six named columns. It can't set `id` or `at`, so app code can't backdate an entry. Tested on PostgreSQL 16.
- **Limit:** this protects against bugs in our code. Someone with the owner's or superuser's password can still change the log. A tamper-evident log (hash chain, or a copy elsewhere) is left out.

**When a user is deleted:** today nobody can delete a user through the app, and that stays. A user with log rows can't be deleted by the owner either: the foreign key refuses. My suggestion for the later account-deletion feature is to delete the log with the rest of that user's data, because it is their personal data.

### What each entry holds

| Event | `action` / `entity` | `before` | `after` | Written by |
| --- | --- | --- | --- | --- |
| Import saved | `import_committed` / `import_batch` | status | status, account id, kind, row count | #50 |
| Import undone | `import_undone` / `import_batch` | status, account id, row count | status | #51 |
| Edit | `created`, `edited` or `deleted` / the table's singular name | the changed fields | the changed fields | Each edit feature |
| Realized P&L changed by new rules | `realized_pnl_recalculated` / `account` | the old closure | the new closure | #202 |
| Sign-in | `sign_in` / `user` | null | provider, whether MFA was reported | PR 4 |

**Realized P&L (#202).** One entry per closure that differs. Each side holds the opening and closing transaction ids, closing date, security id, realized P&L, currency and `calc_version`. For example, with made-up numbers:

```json
{"open_txn_id": "…", "close_txn_id": "…", "close_date": "2026-02-02", "security_id": "…",
 "realized_pnl": "500.000000", "currency": "USD", "calc_version": 1}
```

- Unknown P&L is `"realized_pnl": null`. A closure that appears or disappears has the whole `before` or `after` null. So the two cases can't be confused.
- The security and date are included because an undo followed by a new import gives the transactions new ids.
- #202 writes its entries in the rebuild's own transaction, so a failed rebuild logs nothing.

**Never in an entry:** tokens, keys, email addresses, file names, broker descriptions, `broker_label`, account names, broker names or notes. If a text field is edited, the entry gives only the field's name, in `text_changed`.

### The one function that writes

`api/audit.py`:

```python
type Value = None | bool | int | str | Decimal | UUID | date | Sequence[str]

@dataclass(frozen=True)
class Entry:
    action: Action        # a Literal of the actions above
    entity: str
    entity_id: UUID
    before: Mapping[str, Value] | None = None
    after: Mapping[str, Value] | None = None

def record(conn: Connection, user_id: UUID, *entries: Entry) -> None
```

- It works in the caller's transaction and never commits. The change and its entry are saved together or not at all.
- **Money:** a `Decimal` is saved as text with its own number of decimals (`"500.000000"`). A `float` is a `TypeError`. NaN and infinity are refused. JSON numbers are used only for whole counts and versions.
- **Text:** only short codes are accepted: letters, underscores and at most 3 digits, up to 40 characters (`preview`, `USD`, `401k`). That catches email addresses, descriptions, full account numbers and session tokens. The error names the field, never its value.
- **Whole numbers:** only 0 to 9,999,999, so a full account number is refused here too.
- **Limit:** the check catches mistakes, not everything. A one-word account name, `x123` or a key made only of letters would pass. The table above and code review cover that.

### Files

- Create `api/migrations/versions/0014_audit_log.py`, `api/audit.py`, `api/tests/test_audit.py`, `api/tests/db/test_audit_log.py`, `api/tests/owner/test_audit_log.py`
- Change `api/tests/db/test_guard.py` (`EXPECTED`, `GRANTS`), `docs/data-model.md` and ADR-0009 (rule 7)

### Steps

- [ ] **1. Failing tests for `record`** (`test_audit.py`, no database):
  - `Decimal("500.000000")` becomes `"500.000000"`, `Decimal("1E+3")` becomes `"1000"`, and an unknown amount stays null
  - `0.1`, `Decimal("NaN")` and `Decimal("Infinity")` are refused
  - these are refused, and the error doesn't contain them: `person@example.test`, `DIVIDEND PAID XYZ`, `12345678`, a `secrets.token_urlsafe(32)` value
- [ ] **2. Failing database tests** (marker `db`, as `fwh_app`):
  - user A reads their own entry; user B, and a transaction with no user, see nothing
  - A can't add an entry for B
  - `UPDATE`, `DELETE`, `TRUNCATE`, and an `INSERT` that sets `id` or `at` all fail with "permission denied"
  - deleting an account leaves its log rows in place
  - a rolled-back transaction leaves no entry
  - A sees nothing when looking for B's entry by its `entity_id`
  - one transaction writes 3,000 entries
  - an entry over 4,096 bytes fails with the name of the check, and the change made before it is undone
  - each check refuses a bad row: blank action, JSON that isn't an object, both sides null, more than 4,096 bytes
- [ ] **3. Failing owner test:** deleting a user who has a log row fails on the foreign key.
- [ ] **4. Update the guard test:** `audit_log` in `EXPECTED`, and exactly these rights in `GRANTS`: `SELECT` and `INSERT` on `user_id`, `action`, `entity`, `entity_id`, `before`, `after`.
- [ ] **5. Write the migration, then `record`,** until all of these pass.
- [ ] **6. Run `make migrations-check`** on an empty throwaway `*_test` database, then `make lint-python test-python`.
- [ ] **7. Update `docs/data-model.md`:** columns, rights, the entry table above, and what is never logged. Record the exception in ADR-0009 rule 7.

**Downgrade:** drops the table, which removes its index, policy and rights. `make migrations-check` proves that the catalog is then the same as before 0014. The log rows are lost, so on a real database take a backup first.

## PR 2: log redaction

**Status:** started on 2026-12-26 as issue #239. Three things differ from the plan below:

- **No new handler on the root logger.** Python's fallback handler, which already prints our warnings, is wrapped instead. So levels and looks stay the same, and no line can appear twice.
- **Lines over 10,000 characters are cut,** as a safety net against a slow pattern.
- **Weak passwords,** such as `postgres`, are hidden only in URLs and query strings, not by their value. Otherwise ordinary words would disappear from harmless lines. This replaces the limit of 8 characters alone.

**Today:** the app has no logging setup of its own. Uvicorn prints its lines through two handlers, and our warnings go through Python's fallback.

**Where it hooks in:** `install_redaction()` in `api/log_redaction.py` runs first in the app's startup, before the sign-in settings are read. It gives the root logger a handler and wraps the formatter of every handler on the root and uvicorn loggers. Redaction then runs on the finished text:

| Source | Covered because |
| --- | --- |
| Our own logs, SQLAlchemy, psycopg, redis | They go through the root handler |
| Uvicorn's access and error lines | Their formatters are wrapped. Tested, also with `--reload` |
| Exceptions, with every chained cause | The traceback is part of the finished text. Tested |
| Settings errors at startup | Uvicorn logs them after the wrap |

**What it hides,** replaced by `[redacted]`:

1. **The app's own secrets, by exact value:** every environment variable whose name ends in `_SECRET`, `_PASSWORD`, `_KEY` or `_KEYS`, and the passwords inside `*_URL` variables. A list, such as `SECRETS_KEYS`, is split at its commas. Values under 8 characters are skipped.
2. **Known shapes:** `Bearer …`, ID tokens (`eyJ….….…`), AI keys (`sk-…`, `AIza…`), passwords in URLs, our session cookie, and `code`, `state`, `token` or `key` in a query string.
3. **Email addresses.**
4. **PostgreSQL's `DETAIL:` and `CONTEXT:` lines.** They can quote a saved value. `hide_parameters`, which we already use, doesn't remove them. PostgreSQL leaves the row out for tables under row-level security, but not for shared tables or malformed JSON (tested).

- **With #213:** that PR removes the query string from the sign-in access lines. This stays as a second layer and doesn't replace it.
- **Long input:** a visitor controls the URL in the access line. A simple email pattern took 26 seconds on a 65,000-character line; one with length limits took 0.06. So every pattern gets a length limit, with a test.
- **Limit:** a random token with no known shape or name can't be recognized. The first rule stays: never log a secret.

**Files:** create `api/log_redaction.py` and `api/tests/test_log_redaction.py`. Change `api/main.py` and `docs/architecture.md`.

- [ ] **1. Failing end-to-end test:** start a real `uvicorn` process on a small test app that calls `install_redaction()`. Planted fake secrets go through our logger, an exception with a chained cause, a query string and a SQLAlchemy error. The process's whole output contains none of them, and still contains the harmless words around them.
- [ ] **2. Failing test on the real app:** its startup wraps every handler before it reads the sign-in settings.
- [ ] **3. Failing unit tests:** one per shape; `reason=invalid_grant` and a normal request line stay unchanged; a 65,000-character line takes under a second.
- [ ] **4. Write the code,** then update the docs and run `make lint-python test-python`.

## PR 3: the encryption helper

`api/secrets/`, a folder that CODEOWNERS already lists. It uses `cryptography`, already installed through PyJWT and now listed as our own dependency.

```python
@dataclass(frozen=True)
class Owner:
    user_id: UUID
    table: Literal["broker_connections", "ai_provider_keys"]
    row_id: UUID

class KeyRing:
    def encrypt(self, secret: SecretStr, owner: Owner) -> str
    def decrypt(self, stored: str, owner: Owner) -> SecretStr

def load_keys(env: Mapping[str, str]) -> KeyRing
```

| Topic | Choice |
| --- | --- |
| Algorithm | AES-256-GCM. A changed or damaged value fails to decrypt; it never gives wrong text |
| Tied to its user | User id, table and row id are authenticated with the secret (as associated data). A value copied to another user or row doesn't decrypt. The row matters too: a key for one AI provider must never be sent to another |
| Nonce | 12 random bytes, new for each encryption |
| Stored as | Text: `v1.<key id>.<nonce and ciphertext, base64url>`. `v1` leaves room for KMS |
| Key version | The key id is the first 8 hex characters of a SHA-256 hash of the key. Nobody has to number keys, and a different key always has a different id in practice |
| Setting | `SECRETS_KEYS`: one or more base64 keys of 32 bytes, separated by commas. The first encrypts and all decrypt. So a new key goes in front, and old values still work |
| In code | Secrets are pydantic `SecretStr`, whose repr is `**********`. The key ring's repr shows only key ids |

**Missing or wrong key:**

| Case | What happens |
| --- | --- |
| No key set | The app starts, as it does without a sign-in provider. Saving a secret fails with `SecretsNotConfigured` |
| Not valid base64, not 32 bytes, or listed twice | The app refuses to start. The error names `SECRETS_KEYS`, never the value |
| A valid key, but not the one used before | Startup can't notice: nothing is stored yet to compare with. Decrypting fails with `SecretUnreadable("unknown_key")`, and the feature asks the user to enter the secret again |
| Damaged value, or wrong user or row | `SecretUnreadable("damaged")` |

Errors are raised outside `except` blocks, as in `api/auth/`, so no library error with a value in it is attached.

**If the key is lost, the stored secrets are lost.** Users would enter them again. The key must be backed up apart from the database.

**Docs disagree:** `docs/data-model.md` says broker and AI secrets live in a key vault, with only a reference (`secret_ref`) in the row. #48 asks for a key from the environment, with KMS later. I suggest following #48: the row holds the encrypted text, in a column named `secret_ciphertext`. This PR changes the docs. The columns come with their own tables, in later issues.

**Files:** create `api/secrets/__init__.py`, `api/secrets/keys.py`, `api/tests/test_secrets.py`, `docs/adr/0015-stored-secrets.md`. Change `api/main.py`, `api/pyproject.toml`, `uv.lock`, `.env.example`, `docker-compose.yml`, `docs/data-model.md`, `docs/architecture.md`, and `AGENTS.md` (one line in the folder list).

- [ ] **1. Failing tests:**
  - encrypting then decrypting returns the secret; doing it twice gives different text
  - another user, table or row gives `damaged`; so does any changed character in the encrypted part
  - with keys `new,old`, a value from `old` decrypts and new values carry `new`'s id; without `old`, it gives `unknown_key`
  - each case in the table above, at startup, through the real app
  - an empty secret, or one that isn't valid Unicode, is refused with a fixed message
  - neither the secret nor the key appears in any `str`, `repr` or formatted traceback
- [ ] **2. Write the code.**
- [ ] **3. `.env.example`:** add `SECRETS_KEYS=` empty, with the command to make one (`openssl rand -base64 32`). A test checks that every secret in that file is empty or starts with `local-dev-only`. Compose passes the setting to the API only.
- [ ] **4. Write ADR-0015** and update the docs, then run `make lint-python test-python` and `make dev`.

## PR 4: log each sign-in

**Not now, because #213 is writing the callback.** This is a small PR after it.

- **Accepted sign-in:** the entry is written in the same transaction as `auth_resolve_user`, right after it returns the user's id, and before the session is made. So there is never a session without an entry. If Redis then fails, there can be an entry without a session.
- **If the entry can't be saved, the sign-in fails.** Both use the same database, so this adds no new way to fail.
- **Provider names:** `AUTH_PROVIDERS` allows names that the log refuses, such as `okta2026` (4 digits) or one over 40 characters. Every sign-in with it would then fail. So this PR gives provider names the same limit at startup, with a test. *(Found in the review of PR 1.)*
- **Refused sign-in:** no entry. There is no user to attach it to, and a row without a user would break the rule that every tenant row has one. The app log already records the provider and a fixed reason code, such as `email_unverified`, and #213 adds the allowlist refusal. Never the email address.
- **Tests, on the real database:** a first and a second sign-in each add one entry for the right user. A refused one adds none. The entry has no email, subject or token. If saving the entry fails, there is no new user and no session.

## Left out

- KMS and the key rotation screen (out of scope in #48), and re-encrypting old values
- A page that shows the log, and exporting it
- Tamper evidence, and deleting old entries
- Account deletion
- The writers in #50, #51 and #202. Each adds its own entries
- Rate limiting of sign-ins (#92)

## Questions, all answered as suggested

1. **Are four PRs in this order right,** with only PR 1 starting now? **Suggested: yes.** I'd open one task issue for each under #48, because the project rule is one issue per PR.
2. **Should the list of actions live in the code, not in a database check?** ADR-0009 rule 7 puts closed lists in the database. Here every new action would then need its own migration, and only one can be open at a time. **Suggested: in the code.** The database checks only the format, and `docs/data-model.md` records the exception.
3. **Should the log be deleted with the user,** once account deletion is built? **Suggested: yes.** Until then, the database refuses to delete a user who has log rows.
4. **Should refused sign-ins stay out of the audit log,** and appear only in the app log with a reason code? **Suggested: yes.**
5. **Should sign-outs be logged too?** #48 asks only for sign-ins, and signing out would then stop working when the database is down. **Suggested: no.**
6. **Should the app start without an encryption key?** **Suggested: yes,** while nothing uses it. Existing `.env` files don't have the setting, so requiring it would break `make dev`.
7. **Should the encrypted secret be stored in its own row,** instead of the key vault that `docs/data-model.md` describes? **Suggested: yes,** as #48 asks. KMS can later protect the key without moving the data.
