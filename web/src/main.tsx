import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { languageReady } from "./i18n";
import { App } from "./App";
import "./styles.css";
import "./chat-layout.css";
import "./talk.css";
import "./inbox/inbox.css";
import "./files/files.css";
import "./infra/infra.css";
import "./desktop/desktop.css";
import "./desktop/leitstand.css";
import "./desktop/schreibtisch.css";
// last: the floors of the narrow layout (16 px fields, 40 px targets) win over the pages above
import "./touch.css";
import { applyChatList, loadChatList } from "./chat/chatListModel";
import { overlayOf } from "./desktop/state";
import { FilmStage, filmOf } from "./talk/FilmStage";

applyChatList(loadChatList());
// the overlay of the desktop client: see-through from the first paint (the desktop sets it too)
if (overlayOf(window.location.search)) document.documentElement.classList.add("tc-overlay");
// the herald's corner window: see-through too
if (new URLSearchParams(window.location.search).get("herald") === "1") document.documentElement.classList.add("tc-herald");

const root = document.getElementById("root");
if (!root) throw new Error("#root element missing");
// the film page of the workshop browser shows the scenes alone (D158), without a sign-in
const film = filmOf(window.location.search);
// drawn once the language's catalogue is there (German is fetched, #886)
void languageReady.then(() =>
  createRoot(root).render(
    <StrictMode>
      {film.length ? <FilmStage names={film} /> : <App />}
    </StrictMode>,
  ),
);
