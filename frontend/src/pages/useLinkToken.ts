import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

/** The `?token=` of an emailed link, read once and then dropped from the address bar, so it
 * stays out of history and any Referer the page sends. */
export function useLinkToken(): string | null {
  const location = useLocation();
  const navigate = useNavigate();
  const [token] = useState(() => new URLSearchParams(location.search).get("token"));

  useEffect(() => {
    if (location.search) void navigate(location.pathname, { replace: true });
  }, [location.pathname, location.search, navigate]);

  return token;
}
