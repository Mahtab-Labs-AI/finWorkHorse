import { type ReactNode, useEffect } from "react";

/** A page's heading and content. Also sets the document title. */
export function Page({ title, children }: { title: string; children: ReactNode }) {
  useEffect(() => {
    document.title = `${title} · finWorkHorse`;
  }, [title]);
  return (
    <>
      <h2 className="text-heading font-semibold">{title}</h2>
      {children}
    </>
  );
}
