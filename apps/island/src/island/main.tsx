import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { CoreClient } from "../lib/core";
import { corePort, getToken } from "../lib/tauri";
import "../styles/tokens.css";
import "../styles/island.css";
import { Island } from "./Island";

// In a plain browser (development), ?port= points the notch at another core (corePort), as in the Office.
const core = new CoreClient(async () => {
  const token = await getToken();
  return token ? `ws://127.0.0.1:${await corePort()}/ws?token=${encodeURIComponent(token)}&client=notch` : null;
  // Requests typed in the chat window are answered there: the notch shows only that Atlas is busy with them.
}, true, ["chat"]);
core.connect();
// Development only: design previews feed the notch events by hand (window.__atlasCore). Not in a build.
if (import.meta.env.DEV) (window as unknown as { __atlasCore: CoreClient }).__atlasCore = core;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Island core={core} />
  </StrictMode>,
);
