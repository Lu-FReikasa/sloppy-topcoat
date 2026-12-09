/** Whether the page was opened to show the D138 layout mock (`?mock=akten`). Kept apart from the
 *  mock itself so that the mock stays in its own chunk. */
export function aktenMockOn(): boolean {
  return new URLSearchParams(window.location.search).get("mock") === "akten";
}
