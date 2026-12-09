# ADR-0077: Email the verify and reset links; alert email only to verified addresses

- **Status:** Accepted
- **Date:** 2026-12-08
- **Spec refs:** §26.1, §26.2, AUTH-003, SEC-014, ADR-0025, ADR-0064

## Problem

Verification and password-reset tokens were issued but never sent, while the API answered
"verification email sent". `email_verified_at` gated nothing, so an alert could email any
address someone typed at sign-up. The SMTP backend had no timeout or retry and always called
STARTTLS. The reset request also leaked whether an account existed: a known address hit the
hourly token limit and got a 429, while an unknown one always got a 202. Sending the email in
the request would leak it through timing too.

## Decision

The auth endpoints email a single-use link (`APP_URL` + `/verify-email` or `/reset-password`,
`?token=`) through the configured email backend, from a FastAPI background task that runs after
the response and the token's commit. Registering sends one, `POST /auth/verify-email/request`
sends one unless the address is already verified, and `POST /auth/password-reset/request` sends
one if the account exists. The reset answer is the same 202 for an unknown address and a
rate-limited one. A failed send is logged (`auth.email.failed`) and the user can ask again. The
pages tell them so, and the token stays valid. The SMTP backend now has a 10 s timeout, three
attempts with 1 s and 2 s backoff on transient failures only (4xx replies, dropped or refused
connections, timeouts), logs attempt, latency and error class only, and has `SMTP_STARTTLS`
(default on) for a local relay. An alert's notification uses the email channel only when its
owner's address is verified; otherwise it is in-app only, and the Alerts page offers the
verification link. The log backend stays the default and the mock, and it never logs a body, so
it never logs a token.

## Consequences

The flows work end to end once `NOTIFICATION_EMAIL_BACKEND=smtp` and `SMTP_*` point at a
provider, with no provider-specific code. Choosing that provider is still the owner's call.
With the default log backend, a developer cannot follow a link, because logging it would log a
secret. To test locally, run an SMTP catcher such as Mailpit (`SMTP_PORT=1025`,
`SMTP_STARTTLS=false`). Alerts created before this change by unverified users fall back to
in-app until those users verify. Background tasks run in the API process, so a crash between
the response and the send loses that one email. The user can ask again, which is cheaper than
an outbox that would store raw tokens. Revisit if sends start failing often enough to need a
queue.
