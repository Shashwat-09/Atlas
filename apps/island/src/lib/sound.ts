/**
 * Atlas's short sounds, made with Web Audio (no sound files). A sound always doubles a visible change in the
 * notch; it never carries meaning on its own.
 *
 * The recipe is the core's (core/buddy/voice/earcon.py, which plays "listen"), so both sound alike: each note is
 * a sine with a little 2nd and 3rd harmonic, a sine an octave below for body, and a copy detuned a few cents
 * left and right, with a soft attack and a short warm room. GAIN brings each to about -23 LUFS, peak under
 * -1 dBFS. "listen" is short and dry (no room): the core plays it into the open microphone. Keep NOTES, PARTIALS, the room and GAIN the same in both files (core/tests/test_earcon.py checks).
 */
let ctx: AudioContext | null = null;

export type Kind = "attention" | "done" | "timer" | "listen" | "error";

const RATE = 44100;
/** [start s, frequency Hz, length s, level, decay time constant s] */
const NOTES: Record<Kind, [number, number, number, number, number][]> = {
  listen: [[0.0, 523.25, 0.12, 0.8, 0.05], [0.06, 783.99, 0.16, 1.0, 0.07]],
  done: [[0.0, 659.25, 0.30, 0.9, 0.12], [0.12, 523.25, 0.55, 1.0, 0.22], [0.12, 392.0, 0.55, 0.35, 0.22]],
  attention: [[0.0, 587.33, 0.28, 0.85, 0.12], [0.13, 880.0, 0.50, 1.0, 0.20], [0.13, 739.99, 0.50, 0.3, 0.20]],
  timer: [[0.0, 659.25, 0.22, 0.9, 0.09], [0.24, 659.25, 0.22, 0.9, 0.09], [0.48, 880.0, 0.60, 1.0, 0.22]],
  error: [[0.0, 440.0, 0.26, 0.9, 0.12], [0.14, 349.23, 0.50, 1.0, 0.20]],
};
const PARTIALS: [number, number][] = [[1.0, 1.0], [2.0, 0.18], [3.0, 0.06], [0.5, 0.5]];
const DETUNE_CENTS = 4.0, DETUNE_LEVEL = 0.35;
const ATTACK_S = 0.012, RELEASE_S = 0.03;
const ROOM_S = 0.45, ROOM_RT60 = 0.4, WET = 0.25;
const EARLY: [number, number][][] = [
  [[7, 0.5], [11, 0.4], [17, 0.32], [23, 0.25], [31, 0.2]],
  [[9, 0.5], [13, 0.4], [19, 0.32], [29, 0.25], [37, 0.2]],
];
export const GAIN: Record<Kind, number> = { listen: 0.1406, done: 0.0848, attention: 0.0799, timer: 0.0942, error: 0.0871 };
/** Sounds with no room. */
const DRY: Kind[] = ["listen"];

/** xorshift32 noise in [-1, 1), the same numbers as earcon.py. */
function noise(seed: number, n: number): Float32Array {
  const out = new Float32Array(n);
  let x = seed >>> 0;
  for (let i = 0; i < n; i++) {
    x = (x ^ (x << 13)) >>> 0;
    x = (x ^ (x >>> 17)) >>> 0;
    x = (x ^ (x << 5)) >>> 0;
    out[i] = x / 2147483648 - 1;
  }
  return out;
}

function roomBuffer(c: BaseAudioContext): AudioBuffer {
  const n = Math.floor(RATE * ROOM_S);
  const buf = c.createBuffer(2, n, RATE);
  const tau = ROOM_RT60 / 6.91;
  [0x1234567, 0x7654321].forEach((seed, ch) => {
    const late = noise(seed, n);
    const ir = buf.getChannelData(ch);
    let acc = 0;
    for (let i = 0; i < n; i++) {
      const t = i / RATE;
      const v = late[i] * Math.exp(-t / tau) * Math.min(1, Math.max(0, (t - 0.012) / 0.02));
      acc = 0.45 * v + 0.55 * acc;
      ir[i] = acc * 0.35;
    }
    for (const [ms, level] of EARLY[ch]) ir[Math.floor((RATE * ms) / 1000)] += level;
    let e = 0;
    for (let i = 0; i < n; i++) e += ir[i] * ir[i];
    const k = 1 / Math.sqrt(e);
    for (let i = 0; i < n; i++) ir[i] *= k;
  });
  return buf;
}

function dryBuffer(c: BaseAudioContext, kind: Kind): AudioBuffer {
  const notes = NOTES[kind];
  const n = Math.floor(RATE * (Math.max(...notes.map(([s, , d]) => s + d)) + 0.01));
  const buf = c.createBuffer(2, n, RATE);
  for (const [start, freq, dur, level, decay] of notes) {
    const m = Math.floor(RATE * dur);
    const i0 = Math.floor(RATE * start);
    [-1, 1].forEach((sign, ch) => {
      const out = buf.getChannelData(ch);
      const f2 = freq * 2 ** ((sign * DETUNE_CENTS) / 1200);
      for (let i = 0; i < m && i0 + i < n; i++) {
        const t = i / RATE;
        let env = Math.exp(-Math.max(t - ATTACK_S, 0) / decay);
        if (t < ATTACK_S) env *= 0.5 - 0.5 * Math.cos((Math.PI * t) / ATTACK_S);
        if (t > dur - RELEASE_S) env *= 0.5 + 0.5 * Math.cos((Math.PI * (t - (dur - RELEASE_S))) / RELEASE_S);
        let tone = 0;
        for (const [r, a] of PARTIALS) tone += a * Math.sin(2 * Math.PI * freq * r * t);
        out[i0 + i] += level * env * (tone + DETUNE_LEVEL * Math.sin(2 * Math.PI * f2 * t));
      }
    });
  }
  return buf;
}

const made = new Map<Kind, AudioBuffer>();
let room: AudioBuffer | null = null;

export function chime(kind: Kind) {
  try {
    ctx ??= new AudioContext();
    if (ctx.state === "suspended") void ctx.resume();
    room ??= roomBuffer(ctx);
    let dry = made.get(kind);
    if (!dry) made.set(kind, (dry = dryBuffer(ctx, kind)));
    const at = ctx.currentTime + 0.02;
    const src = ctx.createBufferSource();
    src.buffer = dry;
    const out = ctx.createGain();
    out.gain.value = GAIN[kind];
    const conv = ctx.createConvolver();
    conv.normalize = false;
    conv.buffer = room;
    const wet = ctx.createGain();
    wet.gain.value = WET;
    src.connect(out);
    if (!DRY.includes(kind)) src.connect(conv).connect(wet).connect(out);
    out.connect(ctx.destination);
    src.start(at);
    src.onended = () => window.setTimeout(() => out.disconnect(), ROOM_S * 1000 + 100);
  } catch {
    /* audio unavailable: the visual change still happens */
  }
}
