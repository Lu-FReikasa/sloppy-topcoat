// The translate function as helpers outside React take it: `useTranslation().t` and `i18n.t` fit, and so
// does a plain fake in a test. Written as two overloads because i18next 27's `TFunction` no longer fits a
// single signature with an optional second parameter; pass options only when there are some.
export type Translate = {
  (key: string): string;
  (key: string, options: Record<string, unknown>): string;
};
