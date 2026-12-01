import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Pages from one codebase: the notch (index.html), its Settings, Atlas Chat and Agents Office windows
// (settings.html, chat.html, office.html) and the phone app (phone.html).
// The phone app is served by the core at /phone/, so asset paths are relative.
export default defineConfig({
  plugins: [react()],
  base: "./",
  clearScreen: false,
  // Rust build output changes constantly and is locked on Windows: never watch it.
  server: { port: 1420, strictPort: true, watch: { ignored: ["**/src-tauri/**"] } },
  build: {
    target: "es2021",
    outDir: "dist",
    rollupOptions: {
      input: {
        island: resolve(__dirname, "index.html"),
        settings: resolve(__dirname, "settings.html"),
        // Atlas Chat (src/chat), opened by the shell's open_chat.
        chat: resolve(__dirname, "chat.html"),
        office: resolve(__dirname, "office.html"),
        phone: resolve(__dirname, "phone.html"),
        // First run of an installed copy (Atlas): src-tauri/src/install.rs.
        setup: resolve(__dirname, "setup.html"),
      },
    },
  },
});
