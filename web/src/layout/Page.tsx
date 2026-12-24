import { type ReactNode, useLayoutEffect } from "react";

/** A page's heading and content. Also sets the document title. */
export function Page({ title, children }: { title: string; children: ReactNode }) {
  // A layout effect, because React runs it again when a page hidden by a loading state comes back.
  useLayoutEffect(() => {
    document.title = `${title} · finWorkHorse`;
  }, [title]);
  return (
    <>
      <h2 className="text-heading font-semibold">{title}</h2>
      {children}
    </>
  );
}
