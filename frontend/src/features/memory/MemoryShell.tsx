// Page frame shared by the Member 2 pages (Knowledge Explorer, Conflict Review):
// Member 1's header/footer styling from styles.css plus links between the pages.
import type { ReactNode } from "react";

export type MemoryPage = "knowledge" | "conflicts";

const PAGES: Array<{ key: MemoryPage; label: string; href: string }> = [
  { key: "knowledge", label: "Knowledge Explorer", href: "/knowledge.html" },
  { key: "conflicts", label: "Conflict Review", href: "/conflicts.html" },
];

export function MemoryShell({
  title,
  current,
  status,
  footer,
  children,
}: {
  title: string;
  current: MemoryPage;
  status: ReactNode;
  footer: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="brand">
          <div className="brand-mark">TM</div>
          <div>
            <div className="eyebrow">TrustMemory - Member 2</div>
            <h1>{title}</h1>
          </div>
        </div>
        <div className="header-status">
          {status}
          <a className="btn btn-small" href="/">
            Agent console
          </a>
        </div>
      </header>
      <nav className="tab-bar" aria-label="Collective memory pages">
        {PAGES.map((page) => (
          <a
            key={page.key}
            href={page.href}
            className={`tab-button memory-tab ${page.key === current ? "tab-active" : ""}`}
            aria-current={page.key === current ? "page" : undefined}
          >
            {page.label}
          </a>
        ))}
      </nav>
      <main className="content-wrap">{children}</main>
      <footer className="app-footer">
        <span>{footer}</span>
      </footer>
    </div>
  );
}
