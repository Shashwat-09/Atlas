import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "../styles/tokens.css";
import "../styles/office.css";
import "../styles/screen.css";
import { Gate } from "./Gate";
import { registerServiceWorker } from "./pwa";
// Last, so the phone's sizes win over the shared parts' own styles (chat-thread.css comes in with the chat).
import "../styles/phone.css";

// Old pairing links carried Atlas's key in the address. Sign-in is a cookie now: forget the key.
try { localStorage.removeItem("buddy.token"); } catch { /* private mode */ }
if (location.hash) history.replaceState(null, "", location.pathname + location.search);

registerServiceWorker();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Gate />
  </StrictMode>,
);
