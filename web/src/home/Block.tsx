import { useId, type ReactNode } from "react";

/** A block of the Overview: its title, with the number of its entries when they count, then the entries. */
export function Block({
  title,
  count,
  action,
  children,
}: {
  title: string | null;
  count?: number;
  action?: ReactNode;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className="home-block" aria-labelledby={title ? id : undefined}>
      {title && (
        <header className="home-head">
          <h2 id={id}>
            {title}
            {count !== undefined && (
              <>
                {" "}
                <span className="home-count">{count}</span>
              </>
            )}
          </h2>
          {action}
        </header>
      )}
      {children}
    </section>
  );
}
