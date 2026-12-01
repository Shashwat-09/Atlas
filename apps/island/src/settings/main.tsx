import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { CoreClient } from "../lib/core";
import { corePort, getToken } from "../lib/tauri";
import "../styles/tokens.css";
import "../styles/island.css";
import "../styles/settings.css";
import { SettingsApp } from "./SettingsApp";

// Its own connection to the core, like the notch's (main.tsx), named so the core's log tells them apart.
// In a plain browser (development), ?port= points the page at another core (corePort).
const core = new CoreClient(async () => {
  const token = await getToken();
  return token ? `ws://127.0.0.1:${await corePort()}/ws?token=${encodeURIComponent(token)}&client=settings` : null;
});
core.connect();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <SettingsApp core={core} />
  </StrictMode>,
);
