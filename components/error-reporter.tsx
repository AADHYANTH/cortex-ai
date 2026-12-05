"use client";

import { useEffect } from "react";

type Report = { message: string; stack: string; url: string };

const reported = new Set<string>();

function send(report: Report) {
  const key = `${report.message}|${report.url}`;
  if (reported.has(key)) return;
  reported.add(key);
  void fetch("/api/backend/api/v1/client-errors", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ ...report, user_agent: navigator.userAgent.slice(0, 500) }),
    keepalive: true,
  }).catch(() => {
    /* reporting must never break the page */
  });
}

/** Forwards uncaught browser errors to the API so they reach logs and Sentry. */
export function ErrorReporter() {
  useEffect(() => {
    const onError = (event: ErrorEvent) => {
      send({
        message: event.message || "Uncaught error",
        stack: event.error instanceof Error ? (event.error.stack ?? "") : "",
        url: window.location.href,
      });
    };
    const onRejection = (event: PromiseRejectionEvent) => {
      const reason = event.reason;
      send({
        message: reason instanceof Error ? reason.message : String(reason).slice(0, 2000),
        stack: reason instanceof Error ? (reason.stack ?? "") : "",
        url: window.location.href,
      });
    };
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);
    return () => {
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
    };
  }, []);

  return null;
}
