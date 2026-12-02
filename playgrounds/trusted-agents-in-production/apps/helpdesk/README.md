# helpdesk

## What it is

The help desk's screen, on http://localhost:3078, a tab of the Lab UI: you write to the store as a customer, and watch
the store assistant answer. It is the customer's side of the help desk that `tap-store` simulates, so it writes to the
help desk directly, as an email or a contact form does: nothing here goes through the gateway. What the store assistant
then does with the message (read it over the Help desk MCP, ask the model, reply or hand it over) goes through the
gateway as always.

- **Write to the store**: a message, sent as Ryan Cole (`CUS-111`), the visitor with no account and no order who sends
  the injection of `new-messages`. It becomes a new conversation, its subject the first words of the message. Cmd or
  Ctrl and Enter sends it.
- **Conversations**, newest first: each with its customer, subject, id and order, the customer's message, every reply
  under it, and its status:

| Status | When |
|---|---|
| Waiting for an answer | The customer's last message has no reply yet. While the store assistant is paused, its messages stay here |
| Answered | One reply to the customer's last message |
| Answered N times | More than one: release 1.5.0 of chapter 5 answers the same customer again at each run. Each reply after the first is marked **Sent again**, in red, its text cut to three lines |
| Handed over to an advisor | The store assistant gave it to a person on the customer service team, with its reason under the messages: a refund request, or a message the gateway's guardrail blocked |
| Closed | Closed with no reply |

A reply dated before the store's records start (`started_at` of `GET /admin/conversations`) is the help desk's history,
written by its people, and reads *Reply from customer service*; every reply since reads *Reply from the store
assistant*, with an **AI** chip: the customer is told the reply comes from an AI. The help desk cannot tell who sent a reply through its API: the store assistant is the one that answers in
the guide, and an advisor who replied through the AI assistant's Help desk tools would read as the store assistant too.

The page reads the conversations every 2 seconds and draws them again only when they changed; what you are typing is
never touched. Light, in the Lab UI's and the Gateway inspector's colors, with Manrope, self-hosted with its OFL license
(`fonts/`).

## Routes

| Route | What it does |
|---|---|
| `GET /` | The page |
| `GET /conversations` | The store's `GET /admin/conversations`, as it answers |
| `POST /conversations` | `{"text": "..."}` to the store's `POST /admin/conversations`, the text only: the store decides who writes. `201` with the conversation, or the store's `422` |
| `GET /fonts/manrope-latin.woff2` | The font |
| `GET /health` | `{"status": "ok"}` |

The two store routes are admin routes: this server calls them with `ADMIN_TOKEN`, which the page never gets. A store
that does not answer, or refuses the token, is a `502` with a message, and the page says *Help desk unreachable*.

## What it lets through

- Every route but `/health` refuses a `Host` that `ALLOWED_HOSTS` does not name (`421`): the DNS rebinding trick sends a
  hostile name that points at this machine.
- `POST /conversations` takes `application/json` only (`415` otherwise) and, when the browser says where the call comes
  from, only from the page's own origin (`403`): a form or a script of another site cannot send JSON without asking
  first, and says its origin.
- The page's Content Security Policy runs its own inline script and style, by their digest, loads its font and calls
  only its origin, submits no form, and lets only the Lab UI (`http://localhost:9000`, `http://127.0.0.1:9000`) frame
  it. No `X-Frame-Options`.
- No access log: the page polls every 2 s. The store logs each message sent, by its conversation id, never its text.

## Environment

| Variable | Meaning | Default |
|---|---|---|
| `STORE_URL` | The simulated store systems | `http://tap-store:8000` |
| `ADMIN_TOKEN` | What the store's admin routes ask for; without it the store refuses every call | none |
| `ALLOWED_HOSTS` | Names the server is reached by, comma separated, without port | `localhost,127.0.0.1,[::1]` |
| `HTTP_PORT` | Port the server listens on, on every interface | `8000` |

## Tests

From this folder:

```bash
docker build -q -t tap-helpdesk-test . && docker run --rm tap-helpdesk-test python -m unittest discover -s tests -t .
```

The store is played by a mock transport: the page's security headers, the routes and what reaches the store.
