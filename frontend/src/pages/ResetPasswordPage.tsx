import { useId, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";

import { Button } from "../components/ui/Button";
import { Input } from "../components/ui/Input";
import { apiRequest } from "../lib/apiClient";
import { PASSWORD_MIN_LENGTH } from "../lib/config";
import { useDocumentTitle } from "../lib/useDocumentTitle";
import { AuthFrame } from "./AuthPage";
import { useLinkToken } from "./useLinkToken";

const EXPIRED = "This link has expired or was already used. Ask for a new one from the sign-in page.";

/** Opened from the password-reset email (AUTH-003, ADR-0077). */
export default function ResetPasswordPage() {
  useDocumentTitle("Choose a new password");
  const token = useLinkToken();
  const id = useId();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(token ? null : EXPIRED);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (password.length < PASSWORD_MIN_LENGTH) {
      setError(`Use at least ${PASSWORD_MIN_LENGTH} characters.`);
      return;
    }
    setBusy(true);
    try {
      await apiRequest("/auth/password-reset/confirm", {
        method: "POST",
        body: { token, new_password: password },
      });
      setDone(true);
    } catch (failure) {
      // A rejected fetch is a network failure; a 4xx is a used or expired token or a weak password.
      setError(
        failure instanceof TypeError
          ? "Can’t reach Assay Desk. Check your connection and try again."
          : failure instanceof Error && /password/i.test(failure.message)
            ? failure.message
            : EXPIRED,
      );
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <AuthFrame title="Password changed">
        <p role="status" className="mt-8 text-sm">
          Your password is changed and every other session is signed out.
        </p>
        <Link
          to="/login"
          className="mt-6 inline-block text-sm font-medium text-primary hover:underline"
        >
          Sign in
        </Link>
      </AuthFrame>
    );
  }

  return (
    <AuthFrame title="Choose a new password">
      <form onSubmit={(event) => void submit(event)} noValidate className="mt-8 space-y-5">
        <div>
          <label htmlFor={`${id}-password`} className="mb-1.5 block text-label text-muted">
            New password
          </label>
          <Input
            id={`${id}-password`}
            type="password"
            autoComplete="new-password"
            autoFocus
            disabled={!token}
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
              if (token) setError(null);
            }}
            aria-invalid={error ? true : undefined}
            aria-describedby={`${id}-password-note`}
            className="h-10"
          />
          <p
            id={`${id}-password-note`}
            role={error ? "alert" : undefined}
            className={`mt-1.5 text-label ${error ? "text-negative" : "text-subtle"}`}
          >
            {error ?? `At least ${PASSWORD_MIN_LENGTH} characters.`}
          </p>
        </div>
        <Button
          type="submit"
          variant="primary"
          loading={busy}
          disabled={!token}
          className="h-10 w-full"
        >
          Change password
        </Button>
      </form>
    </AuthFrame>
  );
}
