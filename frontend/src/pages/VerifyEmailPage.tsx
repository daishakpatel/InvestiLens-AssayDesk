import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { apiRequest } from "../lib/apiClient";
import { useDocumentTitle } from "../lib/useDocumentTitle";
import { AuthFrame } from "./AuthPage";
import { useLinkToken } from "./useLinkToken";

type State = "checking" | "verified" | "failed";

/** Opened from the verification email (AUTH-003, ADR-0077): confirms the address on arrival. */
export default function VerifyEmailPage() {
  useDocumentTitle("Verify your email");
  const token = useLinkToken();
  const [state, setState] = useState<State>(token ? "checking" : "failed");
  const sent = useRef(false); // the token is single-use: StrictMode's second effect must not resend

  useEffect(() => {
    if (!token || sent.current) return;
    sent.current = true;
    apiRequest("/auth/verify-email/confirm", { method: "POST", body: { token } }).then(
      () => setState("verified"),
      () => setState("failed"),
    );
  }, [token]);

  return (
    <AuthFrame title="Verify your email">
      <p role="status" className="mt-8 text-sm">
        {state === "checking" && "Checking your link…"}
        {state === "verified" && "Your email is verified. Alerts set to email will now reach you."}
        {state === "failed" &&
          "This link has expired or was already used. Sign in and send a new one from the Alerts page."}
      </p>
      {state !== "checking" && (
        <Link
          to={state === "verified" ? "/alerts" : "/login"}
          className="mt-6 inline-block text-sm font-medium text-primary hover:underline"
        >
          {state === "verified" ? "Go to Alerts" : "Sign in"}
        </Link>
      )}
    </AuthFrame>
  );
}
