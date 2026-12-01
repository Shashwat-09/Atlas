import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ErrorBoundary } from "../island/ErrorBoundary";
import { CoreClient } from "../lib/core";
import { corePort, getToken, invoke } from "../lib/tauri";
import "../styles/tokens.css";
import "../styles/island.css";
import "../styles/office.css";
import { forgetClosed, Office } from "./Office";

// In a plain browser (development), ?port= points the page at another core (corePort).
const core = new CoreClient(async () => {
  const token = await getToken();
  return token ? `ws://127.0.0.1:${await corePort()}/ws?token=${encodeURIComponent(token)}&client=office` : null;
});
forgetClosed(core);
core.connect();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <main className="of-window">
      <ErrorBoundary>
        <Office core={core} onSetup={() => { invoke("open_settings", { page: "connections" }).catch(() => {}); }} />
      </ErrorBoundary>
    </main>
  </StrictMode>,
);
