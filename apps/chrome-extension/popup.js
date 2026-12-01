const TEXT = {
  connected: ["Connected to Atlas", "Atlas can open, switch and close your tabs."],
  pairing: ["Waiting for approval", "Allow the request in Atlas's notch at the top of your screen."],
  disconnected: ["Atlas isn't running", "Start Atlas on this laptop. This extension reconnects by itself."],
};

function show(state) {
  const [label, detail] = TEXT[state] || TEXT.disconnected;
  document.getElementById("title").className = state;
  document.getElementById("label").textContent = label;
  document.getElementById("detail").textContent = detail;
}

chrome.runtime.sendMessage({ type: "get_state" }, (r) => show(r ? r.state : "disconnected"));
chrome.runtime.onMessage.addListener((m) => m.type === "state" && show(m.state));
document.getElementById("reconnect").onclick = () => chrome.runtime.sendMessage({ type: "reconnect" });
document.getElementById("forget").onclick = () => chrome.runtime.sendMessage({ type: "forget" });
