import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { CoreClient } from "../lib/core";
import { ChatStore } from "../lib/chat";
import { corePort, getToken } from "../lib/tauri";
import "../styles/tokens.css";
import "../styles/chat.css";
import { ChatApp } from "./ChatApp";

// Its own connection to the core, named so the core's log tells it apart (client=chat). Requests sent here come
// back as events stamped with this window's conversations (source "chat"). In a plain browser, ?port= and ?token=.
const core = new CoreClient(async () => {
  const token = await getToken();
  return token ? `ws://127.0.0.1:${await corePort()}/ws?token=${encodeURIComponent(token)}&client=chat` : null;
});
const store = new ChatStore(core);
core.connect();
// Development only: previews can drive the window by hand. Not in a build.
if (import.meta.env.DEV) Object.assign(window as object, { __atlasCore: core, __atlasChat: store });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ChatApp core={core} store={store} />
  </StrictMode>,
);
