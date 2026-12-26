import { useState } from "react";
import type { ApiClient } from "../api/client";
import { usePersonas } from "./personaUi";
import { Wizard } from "./Wizard";

/** The first-start wizard, for a new user only: put away, it never opens by itself again (it is
 *  under Settings › Assistant). Mounted once, for the whole app. */
export function PersonaPrompt({ api }: { api: ApiClient }) {
  const { library, reload } = usePersonas(api);
  const [seen, setSeen] = useState(false);
  if (!library?.wizard.show || seen) return null;
  return <Wizard api={api} onClose={() => setSeen(true)} onDone={reload} />;
}
