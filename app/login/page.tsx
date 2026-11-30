import Link from "next/link";
import { ArrowRight, ShieldCheck } from "lucide-react";
import { authenticate } from "./actions";

export const dynamic = "force-dynamic";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string; mode?: string; next?: string }>;
}) {
  const params = await searchParams;
  const mode = params.mode === "register" ? "register" : "login";
  const error = params.error;
  const next = params.next ?? "/";

  return (
    <div className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <div className="relative hidden flex-col justify-between overflow-hidden border-r border-line p-12 lg:flex grid-texture">
        <span className="text-xs uppercase tracking-[0.24em] text-muted">
          Private knowledge console
        </span>
        <div className="max-w-lg">
          <h2 className="text-4xl font-semibold leading-tight tracking-tight">
            Your documents,
            <br />
            finally <span className="text-signal">answerable</span>.
          </h2>
          <p className="mt-5 text-sm leading-relaxed text-muted">
            Cortex indexes approved sources with hybrid retrieval — pgvector semantics fused
            with PostgreSQL full-text — and answers only from what it retrieved. Every claim
            points at a chunk, a page or a line range.
          </p>
          <dl className="mt-10 grid grid-cols-3 gap-4 border-t border-line pt-6 text-xs">
            <div>
              <dt className="text-muted">Retrieval</dt>
              <dd className="mt-1 font-mono text-ink">RRF · k=60</dd>
            </div>
            <div>
              <dt className="text-muted">Citations</dt>
              <dd className="mt-1 font-mono text-ink">validated</dd>
            </div>
            <div>
              <dt className="text-muted">Isolation</dt>
              <dd className="mt-1 font-mono text-ink">per workspace</dd>
            </div>
          </dl>
        </div>
        <p className="text-[11px] text-muted">
          Phase 1 · ingestion · hybrid search · cited answers
        </p>
      </div>

      <div className="flex items-center justify-center px-6 py-16">
        <div className="w-full max-w-sm">
          <div className="mb-8">
            <div className="mb-5 flex items-center gap-2.5">
              <span className="flex h-8 w-8 items-center justify-center rounded-md border border-signal/40 bg-signal/10">
                <span className="h-1.5 w-1.5 rounded-full bg-signal" />
              </span>
              <span className="text-sm font-semibold tracking-[0.22em]">CORTEX</span>
            </div>
            <h1 className="text-2xl font-semibold tracking-tight">
              {mode === "login" ? "Sign in to your workspace" : "Create your workspace"}
            </h1>
            <p className="mt-2 text-sm leading-relaxed text-muted">
              {mode === "login"
                ? "Ask your documents, notes and PDFs — every answer carries its source."
                : "One private workspace, your approved sources, cited answers."}
            </p>
          </div>

          <form action={authenticate} className="space-y-3">
            <input type="hidden" name="mode" value={mode} />
            <input type="hidden" name="next" value={next} />
            {mode === "register" ? (
              <div>
                <label htmlFor="name" className="mb-1.5 block text-xs text-muted">
                  Display name
                </label>
                <input
                  id="name"
                  name="display_name"
                  placeholder="Ada Lovelace"
                  autoComplete="name"
                  className="focus-ring h-10 w-full rounded-md border border-line bg-canvas/70 px-3 text-sm text-ink placeholder:text-muted"
                />
              </div>
            ) : null}
            <div>
              <label htmlFor="email" className="mb-1.5 block text-xs text-muted">
                Email
              </label>
              <input
                id="email"
                name="email"
                type="email"
                required
                placeholder="you@example.com"
                autoComplete="email"
                className="focus-ring h-10 w-full rounded-md border border-line bg-canvas/70 px-3 text-sm text-ink placeholder:text-muted"
              />
            </div>
            <div>
              <label htmlFor="password" className="mb-1.5 block text-xs text-muted">
                Password
              </label>
              <input
                id="password"
                name="password"
                type="password"
                required
                minLength={8}
                placeholder="At least 8 characters"
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                className="focus-ring h-10 w-full rounded-md border border-line bg-canvas/70 px-3 text-sm text-ink placeholder:text-muted"
              />
            </div>

            {error ? (
              <p
                role="alert"
                className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger"
              >
                {error}
              </p>
            ) : null}

            <button
              type="submit"
              className="focus-ring mt-1 inline-flex h-10 w-full items-center justify-center gap-2 rounded-md bg-signal text-sm font-medium text-[#04110e] transition-colors hover:bg-[#7ff0dc]"
            >
              {mode === "login" ? "Sign in" : "Create workspace"}
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>

          <Link
            href={mode === "login" ? "/login?mode=register" : "/login"}
            className="focus-ring mt-5 inline-block text-xs text-muted transition-colors hover:text-ink"
          >
            {mode === "login"
              ? "No account yet? Create your workspace"
              : "Already have an account? Sign in"}
          </Link>

          <p className="mt-8 flex items-start gap-2 text-[11px] leading-relaxed text-muted">
            <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            Your content is workspace-scoped. Secrets files are rejected before storage, and
            answers never cite evidence that was not retrieved.
          </p>
        </div>
      </div>
    </div>
  );
}
