// Atlas's bridge into Chrome. Keeps a WebSocket open to the Atlas core on this
// laptop (127.0.0.1 only) and answers its tab commands.
//
// Pairing: the first time, the core shows "Connect Atlas's Chrome extension?" in
// the notch. After you allow it, the core sends a key that is kept in this
// extension's local storage; later connections use it directly.

const CORE = "ws://127.0.0.1:47600/ext";
let ws = null;
let retry = 0;
let state = "disconnected"; // disconnected | pairing | connected

async function getToken() {
  const { token } = await chrome.storage.local.get("token");
  return token || "";
}

function setState(s) {
  state = s;
  chrome.action.setBadgeText({ text: s === "connected" ? "" : s === "pairing" ? "…" : "off" });
  chrome.action.setBadgeBackgroundColor({ color: s === "pairing" ? "#ff9f0a" : "#666" });
  chrome.runtime.sendMessage({ type: "state", state: s }).catch(() => {});
}

async function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  const token = await getToken();
  const sock = new WebSocket(`${CORE}?token=${encodeURIComponent(token)}`);
  ws = sock;
  sock.onopen = () => {
    retry = 0;
    setState(token ? "connected" : "pairing");
  };
  sock.onmessage = (m) => onMessage(sock, JSON.parse(m.data));
  sock.onclose = () => {
    if (ws === sock) ws = null;
    setState("disconnected");
    retry = Math.min(retry + 1, 6);
    setTimeout(connect, 500 * 2 ** retry);
  };
  sock.onerror = () => sock.close();
}

async function onMessage(sock, msg) {
  if (msg.type === "pong") return;
  if (msg.type === "pair_required") {
    await chrome.storage.local.remove("token");
    setState("pairing");
    sock.send(JSON.stringify({ type: "pair_request", name: "Chrome" }));
    return;
  }
  if (msg.type === "paired") {
    await chrome.storage.local.set({ token: msg.token });
    setState("connected");
    return;
  }
  if (msg.type === "pair_denied") {
    setState("disconnected");
    return;
  }
  if (!msg.cmd) return;
  let reply;
  try {
    reply = { id: msg.id, result: await run(msg.cmd, msg.args || {}) };
  } catch (e) {
    reply = { id: msg.id, error: String(e && e.message ? e.message : e) };
  }
  if (sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify(reply));
}

function host(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}

function matches(tab, q) {
  const needle = q.toLowerCase();
  return host(tab.url || "").includes(needle) || (tab.title || "").toLowerCase().includes(needle);
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab;
}

async function focusWindow(windowId) {
  await chrome.windows.update(windowId, { focused: true });
}

async function run(cmd, args) {
  switch (cmd) {
    case "open_url": {
      const wins = await chrome.windows.getAll({ windowTypes: ["normal"] });
      if (!wins.length) {
        await chrome.windows.create({ url: args.url, focused: true });
        return true;
      }
      const tab = await chrome.tabs.create({ url: args.url, active: true });
      await focusWindow(tab.windowId);
      return true;
    }
    case "new_tab": {
      const tab = await chrome.tabs.create({ active: true });
      await focusWindow(tab.windowId);
      return true;
    }
    case "close_tabs": {
      if (args.match === "current") {
        const tab = await activeTab();
        if (!tab) return 0;
        await chrome.tabs.remove(tab.id);
        return 1;
      }
      const tabs = (await chrome.tabs.query({})).filter((t) => matches(t, args.match));
      if (tabs.length) await chrome.tabs.remove(tabs.map((t) => t.id));
      return tabs.length;
    }
    case "switch_tab": {
      const tab = (await chrome.tabs.query({})).find((t) => matches(t, args.match));
      if (!tab) return null;
      await chrome.tabs.update(tab.id, { active: true });
      await focusWindow(tab.windowId);
      return tab.title;
    }
    case "list_tabs": {
      const tabs = await chrome.tabs.query({});
      return tabs.map((t) => ({ title: t.title, url: t.url, active: t.active }));
    }
    case "page_text": {
      const tab = await activeTab();
      if (!tab || !/^https?:/.test(tab.url || "")) throw new Error("the active tab isn't a web page");
      const [res] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => `${document.title}\n${location.href}\n\n${document.body ? document.body.innerText : ""}`,
      });
      return (res && res.result ? res.result : "").slice(0, 20000);
    }
    default:
      throw new Error(`unknown command ${cmd}`);
  }
}

// Messages keep a Manifest V3 service worker alive (Chrome 116+); an alarm restarts it if Chrome stopped it.
setInterval(() => {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ping" }));
}, 20000);
chrome.alarms.create("buddy-keepalive", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener(() => connect());
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.runtime.onMessage.addListener((msg, _sender, send) => {
  if (msg.type === "get_state") send({ state });
  if (msg.type === "reconnect") {
    if (ws) ws.close();
    connect();
  }
  if (msg.type === "forget") {
    chrome.storage.local.remove("token").then(() => {
      if (ws) ws.close();
    });
  }
});
connect();
