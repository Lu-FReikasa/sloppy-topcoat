// Where the workshop browser opens its page (E6-02, deploy/workshop/browser/helper.mjs). The GUI
// routes after the "#", so a path is a route there: "/projects" opens `${base}/#/projects`. The
// root page with a query ("/?overlay=1") is the exception: the page reads that query from
// location.search (the overlay of the desktop client, #43), so it goes before the "#".
export function startUrl(base, path) {
  if (path.startsWith("/?")) return `${base}${path}#/`;
  return `${base}/#${path}`;
}
