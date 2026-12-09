// The service worker of Topcoat's browser extension (#322, D131): see agent.js.
import { createAgent } from "./agent.js";

createAgent(chrome).start();
