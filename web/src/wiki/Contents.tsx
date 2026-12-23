import { useTranslation } from "react-i18next";

/** "On this page": the headings of the open page; nothing for a page with one heading. */
export function Contents({ items }: { items: readonly { id: string; text: string }[] }) {
  const { t } = useTranslation();
  if (items.length < 2) return null;
  return (
    <nav className="wiki-toc" aria-label={t("wiki.onThisPage")}>
      <h2>{t("wiki.onThisPage")}</h2>
      <ul>
        {items.map((h) => (
          <li key={h.id}>
            <a
              href={`#${h.id}`}
              onClick={(e) => {
                e.preventDefault();
                document.getElementById(h.id)?.scrollIntoView({ behavior: "smooth", block: "start" });
              }}
            >
              {h.text}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
