"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  Brain,
  Database,
  Files,
  FlaskConical,
  GitBranch,
  LayoutDashboard,
  LogOut,
  RefreshCw,
  MessageSquare,
  Search,
  Settings,
  Share2,
} from "lucide-react";
import { api } from "@/lib/api";
import type { User } from "@/lib/types";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/documents", label: "Documents", icon: Files },
  { href: "/search", label: "Search", icon: Search },
  { href: "/chat", label: "Ask", icon: MessageSquare },
  { href: "/graph", label: "Knowledge graph", icon: Share2 },
  { href: "/memory", label: "Memory", icon: Brain },
  { href: "/sync", label: "Sync", icon: RefreshCw, tag: "Phase 6" },
  { href: "/github", label: "GitHub", icon: GitBranch, tag: "Phase 7" },
  { href: "/research", label: "Research", icon: FlaskConical, tag: "Phase 3" },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [user, setUser] = useState<User | null>(null);

  useEffect(() => {
    api<User>("/auth/me")
      .then(setUser)
      .catch(() => setUser(null));
  }, []);

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    window.location.href = "/login";
  }

  const nav = (
    <nav
      aria-label="Primary"
      className="flex flex-1 gap-0.5 overflow-x-auto px-3 py-2 lg:flex-col lg:gap-0 lg:overflow-visible lg:py-0"
    >
      {NAV.map((item) => {
        const active =
          item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
        const Icon = item.icon;
        return (
          <Link
            key={item.href}
            href={item.href}
            className={cn(
              "group flex items-center gap-3 whitespace-nowrap rounded-md px-3 py-2 text-[13px] transition-colors",
              active
                ? "bg-raised text-ink"
                : "text-muted hover:bg-raised/60 hover:text-ink",
            )}
          >
            <Icon
              className={cn(
                "h-4 w-4 shrink-0",
                active ? "text-signal" : "text-muted group-hover:text-ink",
              )}
            />
            <span className="lg:flex-1">{item.label}</span>
            {item.tag ? (
              <span className="rounded border border-line px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-muted">
                {item.tag}
              </span>
            ) : null}
          </Link>
        );
      })}
    </nav>
  );

  return (
    <div className="flex min-h-screen flex-col lg:flex-row">
      <aside className="flex flex-col border-b border-line bg-[#0a0c0e] lg:fixed lg:inset-y-0 lg:left-0 lg:w-[248px] lg:border-b-0 lg:border-r">
        <div className="flex h-14 items-center gap-2.5 px-5 lg:h-16">
          <Logo />
          <div>
            <div className="text-[13px] font-semibold tracking-[0.18em] text-ink">CORTEX</div>
            <div className="text-[10px] uppercase tracking-[0.14em] text-muted">Knowledge intelligence</div>
          </div>
        </div>
        {nav}
        <div className="hidden border-t border-line p-3 lg:block">
          <div className="rounded-lg border border-line bg-panel px-3 py-2.5">
            <div className="flex items-center gap-2 text-xs text-muted">
              <Database className="h-3.5 w-3.5" />
              <span className="truncate">{user?.workspace_name ?? "Workspace"}</span>
            </div>
            <div className="mt-1 truncate text-[11px] text-muted">
              {user?.email ?? "connecting…"}
            </div>
            <button
              onClick={logout}
              className="focus-ring mt-2.5 flex items-center gap-1.5 text-[11px] text-muted transition-colors hover:text-danger"
            >
              <LogOut className="h-3 w-3" /> Sign out
            </button>
          </div>
        </div>
      </aside>

      <div className="flex min-h-screen flex-1 flex-col lg:pl-[248px]">
        <header className="flex h-12 items-center justify-between gap-3 border-b border-line px-4 lg:hidden">
          <div className="flex items-center gap-2 text-xs text-muted">
            <Database className="h-3.5 w-3.5" />
            <span className="truncate">{user?.workspace_name ?? "Workspace"}</span>
          </div>
          <button
            onClick={logout}
            className="focus-ring flex items-center gap-1.5 text-[11px] text-muted transition-colors hover:text-danger"
          >
            <LogOut className="h-3 w-3" /> Sign out
          </button>
        </header>
        <main className="flex-1 px-4 py-6 sm:px-6 lg:px-10 lg:py-8">{children}</main>
      </div>
    </div>
  );
}

function Logo() {
  return (
    <span className="relative flex h-7 w-7 items-center justify-center rounded-md border border-signal/40 bg-signal/10">
      <span className="h-1.5 w-1.5 rounded-full bg-signal" />
      <span className="absolute inset-0 rounded-md border border-signal/10" />
    </span>
  );
}
