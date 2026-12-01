import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "../styles/tokens.css";
import "../styles/setup.css";
import { Setup } from "./Setup";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Setup />
  </StrictMode>,
);
