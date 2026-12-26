// Page frame shared by the Member 2 pages (Knowledge Explorer, Conflict Review):
// Member 1's header/footer styling from styles.css plus links between the pages.
import type { ReactNode } from "react";
import {SiteNav} from "../../components/shared/SiteNav";
import "../../experience.css";
import "../../butter-ui.css";

export type MemoryPage = "knowledge" | "conflicts";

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
    <div className="app-shell experience">
      <SiteNav current={current}/>
      <div className="content-wrap memory-intro"><div className="page-intro memory-heading"><div><p className="kicker">{title}</p><h1>{current === 'knowledge' ? 'Find what your team has learned.' : 'Two lessons. One decision.'}</h1></div>{current==='knowledge'&&<img src="/knowledge-illustration.svg" alt="Person exploring evidence at a laptop"/>}</div><div className="memory-shell-meta"><details><summary>Memory connection & permissions</summary>{status}</details></div></div>
      <main id="main-content" className="content-wrap">{children}</main>
      <footer className="app-footer">
        <span>{footer}</span>
      </footer>
    </div>
  );
}
