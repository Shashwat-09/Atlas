// The chat store (src/lib/chat/store.ts) against a fake core: each message reaches the core exactly once.
// Run: npm test (node --test). store.ts is bundled with esbuild (vite's own) first.
import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

globalThis.window ??= { setTimeout, clearTimeout };

const entry = fileURLToPath(new URL("../src/lib/chat/store.ts", import.meta.url));
const out = await build({ entryPoints: [entry], bundle: true, format: "esm", platform: "neutral", write: false, logLevel: "silent" });
const { ChatStore, NEW_KEY } = await import(`data:text/javascript;base64,${Buffer.from(out.outputFiles[0].text).toString("base64")}`);

/** A core that answers chat.send when told to (or at once), and, like the real one, knows a client id it has seen. */
function fakeCore({ connected = true, auto = false } = {}) {
  const subs = new Set(), evs = new Set();
  let st = { connected };
  const sends = [], held = [], seen = new Map(), ran = [];
  let nextConv = 1, nextRid = 100;
  const answer = (p) => {
    if (p.cid && seen.has(p.cid)) return { ...seen.get(p.cid), repeat: true };
    const r = { rid: nextRid++, conv: p.conv ?? `c${nextConv++}` };
    ran.push(p.text);
    if (p.cid) seen.set(p.cid, r);
    return r;
  };
  return {
    sends, held, ran, stored: [],
    get: () => st,
    subscribe: (f) => (subs.add(f), () => subs.delete(f)),
    onEvent: (f) => (evs.add(f), () => evs.delete(f)),
    setConnected(c) { st = { connected: c }; subs.forEach((f) => f()); },
    send() {},
    request(type, p) {
      if (type === "chat.send") {
        sends.push(p);
        if (auto) return new Promise((res) => setTimeout(() => res(answer(p)), 2));
        return new Promise((res, rej) => held.push({ ok: () => res(answer(p)), lost: (e) => { answer(p); rej(e); } }));
      }
      if (type === "chat.messages") return Promise.resolve({ items: this.stored, title: "t" });
      return Promise.resolve({ items: [] });
    },
    async release() {
      while (held.length) { held.shift().ok(); await tick(); }
    },
  };
}

const tick = (ms = 5) => new Promise((r) => setTimeout(r, ms));
const threads = (s) => Object.fromEntries(Object.entries(s.get().threads)
  .filter(([, t]) => t.items.length).map(([k, t]) => [k, t.items.filter((m) => m.role === "user").map((m) => m.content)]));

test("two messages typed into a new chat before the first is accepted go once each, into one chat", async () => {
  const core = fakeCore();
  const s = new ChatStore(core);
  await tick();
  s.send("open spotify");
  s.send("play some jazz");
  await tick();
  assert.equal(core.sends.length, 1, "the second waits for the new chat's conversation");
  await core.release();
  await tick();
  assert.deepEqual(core.sends.map((p) => [p.text, p.conv]), [["open spotify", undefined], ["play some jazz", "c1"]]);
  assert.deepEqual(core.ran, ["open spotify", "play some jazz"]);
  assert.deepEqual(threads(s), { c1: ["open spotify", "play some jazz"] });
  assert.equal(s.get().current, "c1");
});

test("messages typed into a new chat while Atlas is away go once each when it is back", async () => {
  const core = fakeCore({ connected: false, auto: true });
  const s = new ChatStore(core);
  s.send("open notepad");
  s.send("type hello world");
  s.send("save it");
  core.setConnected(true);
  await tick(100);
  assert.deepEqual(core.sends.map((p) => [p.text, p.conv]),
    [["open notepad", undefined], ["type hello world", "c1"], ["save it", "c1"]]);
  assert.deepEqual(threads(s), { c1: ["open notepad", "type hello world", "save it"] });
  assert.ok(s.get().threads.c1.items.filter((m) => m.role === "user").every((m) => m.status === "done"));
});

test("a message whose reply was lost to a dropped connection is sent again with the same client id, and runs once", async () => {
  const core = fakeCore();
  const s = new ChatStore(core);
  await tick();
  s.send("open notepad");
  await tick();
  core.setConnected(false); // the reply never came (this fake doesn't reject: the late reply comes after the resend)
  await tick();
  core.setConnected(true);
  await tick();
  assert.equal(core.sends.length, 2);
  assert.equal(core.sends[0].cid, core.sends[1].cid);
  await core.release();
  await tick();
  assert.deepEqual(core.ran, ["open notepad"]);
  assert.deepEqual(threads(s), { c1: ["open notepad"] });
});

test("a rejected send while offline waits and goes again with its client id; an existing chat too", async () => {
  const core = fakeCore();
  const s = new ChatStore(core);
  await tick();
  s.send("first");
  await tick();
  await core.release();
  await tick();
  s.send("second"); // into c1
  await tick();
  core.setConnected(false);
  core.held.shift().lost(new Error("closed")); // the core took it, the reply is lost: the client rejects
  await tick();
  assert.equal(s.get().threads.c1.items.find((m) => m.content === "second").status, "queued");
  core.setConnected(true);
  await tick();
  await core.release();
  await tick();
  const seconds = core.sends.filter((p) => p.text === "second");
  assert.equal(seconds.length, 2);
  assert.equal(seconds[0].cid, seconds[1].cid);
  assert.deepEqual(core.ran, ["first", "second"]);
});

test("Retry on a research acknowledgement sends the request in Research mode again, after a reload too", async () => {
  const core = fakeCore({ auto: true });
  core.stored = [
    { id: 5, role: "user", content: "best laptops under 60000", created_at: 1, mode: "research" },
    { id: 6, role: "assistant", content: "Researching best laptops under 60000.", created_at: 2, reply_to: 5, kind: "message" },
  ];
  const s = new ChatStore(core);
  await tick();
  s.open("c9");
  await tick(20);
  const ack = s.get().threads.c9.items.find((m) => m.role === "assistant");
  s.retry("c9", ack);
  await tick(20);
  assert.equal(core.sends.at(-1).mode, "research");
  assert.equal(core.sends.at(-1).conv, "c9");
});

test("the new chat's key is still the empty thread afterwards", async () => {
  const core = fakeCore({ auto: true });
  const s = new ChatStore(core);
  await tick();
  s.send("hello");
  await tick(30);
  assert.equal(s.get().threads[NEW_KEY].items.length, 0);
});
