//! When resting the pointer on the notch opens it.
//!
//! The notch sits over the top centre of the screen, where browser tabs, title bars and search boxes are. Passing
//! over it, clicking near it or dragging a window past it must never open it. It opens only when the pointer comes
//! to rest on the island itself: inside its rectangle, still (within the system's hover box) for the rest time, with
//! no mouse button down since the rest began, no window being moved or resized, no fullscreen app, and not right
//! after the panel closed. Then the watcher emits 'hover_rest' once.
//!
//! Only a pointer that moved onto the island starts a rest. When the island grows under a pointer that stayed put
//! (a song starts, an agent's dots appear), or keys are typed while the pointer sits on it, nothing opens until the
//! pointer moves again.
//!
//! The rule is pure (samples in, yes or no out) so it is tested without a window; the watcher in lib.rs feeds it a
//! sample about every 16 ms. The browser preview runs the same rule (src/island/restRule.ts).

/// The panel doesn't open from a rest this soon after it closed.
pub const REOPEN_GAP_MS: u64 = 600;
/// The rest time: notch.hover_delay_ms, kept within these bounds.
pub const DEFAULT_DELAY_MS: u64 = 450;
pub const MIN_DELAY_MS: u64 = 150;
pub const MAX_DELAY_MS: u64 = 2000;
/// Windows' own hover box (SPI_GETMOUSEHOVERWIDTH / HEIGHT) when it can't be read.
pub const DEFAULT_BOX: i32 = 4;

/// How the notch opens from the pointer (the setting notch.hover_open).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OpenMode {
    /// Rest on the island for the rest time (a click still opens it at once).
    Rest,
    /// Only a click opens it.
    Click,
}

impl OpenMode {
    pub fn parse(s: &str) -> Option<Self> {
        match s {
            "rest" => Some(OpenMode::Rest),
            "click" => Some(OpenMode::Click),
            _ => None,
        }
    }
}

/// A rest time from the setting, kept within bounds (a broken value gets the default).
pub fn clamp_delay(ms: f64) -> u64 {
    if !ms.is_finite() {
        return DEFAULT_DELAY_MS;
    }
    (ms.round().max(0.0) as u64).clamp(MIN_DELAY_MS, MAX_DELAY_MS)
}

/// The island's hit rectangle in the window's logical pixels.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Rect {
    /// Edges count as inside. An empty rectangle (hidden over a fullscreen app) holds nothing.
    pub fn contains(&self, x: f64, y: f64) -> bool {
        self.w > 0.0 && self.h > 0.0 && x >= self.x && x <= self.x + self.w && y >= self.y && y <= self.y + self.h
    }
}

/// One look at the pointer and the desktop.
#[derive(Clone, Copy, Debug, Default)]
pub struct Sample {
    /// Milliseconds on any steady clock.
    pub at_ms: u64,
    /// The pointer in screen pixels (the hover box is in pixels too).
    pub x: i32,
    pub y: i32,
    /// Inside the island's hit rectangle.
    pub inside: bool,
    /// A mouse button (left, right or middle) is down, or was pressed since the last sample.
    pub button: bool,
    /// The foreground window is being moved or resized.
    pub moving_window: bool,
    /// Another app covers the screen.
    pub fullscreen: bool,
    /// Keyboard (or wheel) input since the last sample while the pointer stayed put: the owner is typing, not
    /// pointing at the island (KeyWatch).
    pub typing: bool,
}

/// Tells keyboard input from pointer movement. Windows' last-input time (GetLastInputInfo) moves on for any input;
/// when it moved on and the pointer did not, the input was a key (or the wheel, or a button, which the caller
/// reads on its own).
#[derive(Clone, Copy, Debug, Default)]
pub struct KeyWatch {
    prev: Option<(u32, i32, i32)>,
}

impl KeyWatch {
    /// `last_input` is GetLastInputInfo's tick, `x`/`y` the pointer now. True when there was input since the last
    /// call that was not the pointer moving.
    pub fn typed(&mut self, last_input: u32, x: i32, y: i32) -> bool {
        matches!(self.prev.replace((last_input, x, y)), Some((t, px, py)) if t != last_input && px == x && py == y)
    }
}

/// The rest rule. Feed it every sample; `step` says when to open.
#[derive(Clone, Debug)]
pub struct RestRule {
    pub mode: OpenMode,
    pub delay_ms: u64,
    /// The system hover box: moving less than this still counts as resting.
    pub box_w: i32,
    pub box_h: i32,
    /// Where and when the current rest began.
    anchor: Option<(i32, i32, u64)>,
    /// A rest may open the panel. Off once it has, and after the panel closes, until the pointer moves again.
    armed: bool,
    closed_at: Option<u64>,
    /// The last sample's pointer and whether it was inside, to tell the island growing under a still pointer
    /// from the pointer moving onto it.
    last: Option<(i32, i32, bool)>,
}

impl RestRule {
    pub fn new(box_w: i32, box_h: i32) -> Self {
        RestRule {
            mode: OpenMode::Rest,
            delay_ms: DEFAULT_DELAY_MS,
            box_w: if box_w > 0 { box_w } else { DEFAULT_BOX },
            box_h: if box_h > 0 { box_h } else { DEFAULT_BOX },
            anchor: None,
            armed: true,
            closed_at: None,
            last: None,
        }
    }

    /// The panel closed. It won't open again from a rest for REOPEN_GAP_MS, nor before the pointer moves:
    /// closing it with the pointer still on the island must not open it again by itself.
    pub fn panel_closed(&mut self, at_ms: u64) {
        self.closed_at = Some(at_ms);
        self.armed = false;
        self.anchor = None;
    }

    /// True once, when this sample completes a rest on the island.
    pub fn step(&mut self, s: Sample) -> bool {
        let last = self.last.replace((s.x, s.y, s.inside));
        if !s.inside {
            self.anchor = None;
            self.armed = true;
            return false;
        }
        if matches!(last, Some((x, y, false)) if x == s.x && y == s.y) || s.typing {
            // The island grew or slid under a pointer that didn't move, or keys are being typed with the pointer
            // on it: the owner isn't pointing at it. Nothing opens until the pointer moves again.
            self.armed = false;
            self.anchor = None;
            return false;
        }
        if s.button || s.moving_window || s.fullscreen {
            // A click, a drag, a window being moved: the rest starts over once it ends.
            self.anchor = None;
            return false;
        }
        let since = match self.anchor {
            Some((ax, ay, t)) if (s.x - ax).abs() * 2 <= self.box_w && (s.y - ay).abs() * 2 <= self.box_h => t,
            Some(_) => {
                // It moved: a new rest begins here, and it may open the panel again.
                self.armed = true;
                self.anchor = Some((s.x, s.y, s.at_ms));
                s.at_ms
            }
            None => {
                self.anchor = Some((s.x, s.y, s.at_ms));
                s.at_ms
            }
        };
        let rested = s.at_ms.saturating_sub(since) >= self.delay_ms;
        let settled = self.closed_at.map_or(true, |c| s.at_ms.saturating_sub(c) >= REOPEN_GAP_MS);
        if self.mode == OpenMode::Rest && self.armed && rested && settled {
            self.armed = false;
            return true;
        }
        false
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const TICK: u64 = 16;

    fn at(t: u64, x: i32, y: i32, inside: bool) -> Sample {
        Sample { at_ms: t, x, y, inside, ..Default::default() }
    }

    /// Runs samples every TICK ms from `from` to `to` (inclusive) and returns the times the rule fired.
    fn run(rule: &mut RestRule, from: u64, to: u64, f: impl Fn(u64) -> Sample) -> Vec<u64> {
        let mut fired = vec![];
        let mut t = from;
        while t <= to {
            if rule.step(f(t)) {
                fired.push(t);
            }
            t += TICK;
        }
        fired
    }

    #[test]
    fn a_fast_pass_over_the_island_does_not_open_it() {
        let mut r = RestRule::new(4, 4);
        // Across the 70 px pill in 200 ms, then away.
        let fired = run(&mut r, 0, 200, |t| at(t, 100 + (t as i32) / 3, 10, true));
        assert!(fired.is_empty());
        assert!(run(&mut r, 216, 2000, |t| at(t, 300, 10, false)).is_empty());
    }

    #[test]
    fn resting_on_the_island_opens_it_once_after_the_delay() {
        let mut r = RestRule::new(4, 4);
        let fired = run(&mut r, 0, 3000, |t| at(t, 380, 12, true));
        assert_eq!(fired.len(), 1);
        assert!(fired[0] >= 450 && fired[0] < 450 + TICK, "fired at {}", fired[0]);
    }

    #[test]
    fn a_small_wobble_inside_the_hover_box_still_counts_as_resting() {
        let mut r = RestRule::new(4, 4);
        let fired = run(&mut r, 0, 1000, |t| at(t, 380 + ((t / TICK) % 3) as i32 - 1, 12, true));
        assert_eq!(fired.len(), 1);
    }

    #[test]
    fn moving_on_the_island_keeps_putting_it_off() {
        let mut r = RestRule::new(4, 4);
        // 3 px every 16 ms: never still for long enough.
        assert!(run(&mut r, 0, 3000, |t| at(t, 300 + (t / TICK) as i32 * 3 % 60, 12, true)).is_empty());
    }

    #[test]
    fn a_held_button_never_opens_it() {
        let mut r = RestRule::new(4, 4);
        let fired = run(&mut r, 0, 3000, |t| Sample { button: true, ..at(t, 380, 12, true) });
        assert!(fired.is_empty());
    }

    #[test]
    fn a_drag_ending_on_the_island_waits_for_the_release_and_a_new_rest() {
        let mut r = RestRule::new(4, 4);
        // Dragging a tab in from the side and holding it over the island for a while.
        assert!(run(&mut r, 0, 300, |t| Sample { button: true, ..at(t, 200 + t as i32, 12, false) }).is_empty());
        assert!(run(&mut r, 316, 1500, |t| Sample { button: true, ..at(t, 380, 12, true) }).is_empty());
        // Released at 1516: it opens only after a full rest from there.
        let fired = run(&mut r, 1516, 3000, |t| at(t, 380, 12, true));
        assert_eq!(fired.len(), 1);
        assert!(fired[0] >= 1516 + 450, "fired at {}", fired[0]);
    }

    #[test]
    fn a_click_restarts_the_rest() {
        let mut r = RestRule::new(4, 4);
        assert!(run(&mut r, 0, 400, |t| at(t, 380, 12, true)).is_empty());
        // A quick click at 416 (pressed since the last sample).
        assert!(!r.step(Sample { button: true, ..at(416, 380, 12, true) }));
        let fired = run(&mut r, 432, 2000, |t| at(t, 380, 12, true));
        assert_eq!(fired.len(), 1);
        assert!(fired[0] >= 432 + 450);
    }

    #[test]
    fn resting_just_beside_the_island_does_not_open_it() {
        let mut r = RestRule::new(4, 4);
        assert!(run(&mut r, 0, 5000, |t| at(t, 460, 12, false)).is_empty());
    }

    #[test]
    fn nothing_opens_over_a_fullscreen_app() {
        let mut r = RestRule::new(4, 4);
        let fired = run(&mut r, 0, 5000, |t| Sample { fullscreen: true, ..at(t, 380, 2, true) });
        assert!(fired.is_empty());
    }

    #[test]
    fn nothing_opens_while_a_window_is_moved_or_resized() {
        let mut r = RestRule::new(4, 4);
        let fired = run(&mut r, 0, 3000, |t| Sample { moving_window: true, ..at(t, 380, 12, true) });
        assert!(fired.is_empty());
    }

    #[test]
    fn it_does_not_open_again_within_600_ms_of_closing() {
        let mut r = RestRule::new(4, 4);
        let fired = run(&mut r, 0, 600, |t| at(t, 380, 12, true));
        assert_eq!(fired.len(), 1);
        // The panel closed at 1000 with the pointer still there: no reopening by itself.
        r.panel_closed(1000);
        assert!(run(&mut r, 1000, 4000, |t| at(t, 380, 12, true)).is_empty());
        // The pointer moves off and back at 4100: closed long ago, so a rest opens it again.
        assert!(!r.step(at(4016, 380, 60, false)));
        let fired = run(&mut r, 4100, 5000, |t| at(t, 380, 12, true));
        assert_eq!(fired.len(), 1);
        // Closed again at 6000; a move and a rest that would be done by 6000 + 466 waits for the 600 ms gap.
        r.panel_closed(6000);
        assert!(!r.step(at(6000, 390, 12, true)));
        let fired = run(&mut r, 6016, 7000, |t| at(t, 380, 12, true));
        assert_eq!(fired.len(), 1);
        assert!(fired[0] >= 6000 + REOPEN_GAP_MS, "fired at {}", fired[0]);
    }

    #[test]
    fn click_mode_never_opens_from_a_rest() {
        let mut r = RestRule::new(4, 4);
        r.mode = OpenMode::Click;
        assert!(run(&mut r, 0, 3000, |t| at(t, 380, 12, true)).is_empty());
    }

    #[test]
    fn the_rest_time_follows_the_setting() {
        let mut r = RestRule::new(4, 4);
        r.delay_ms = clamp_delay(800.0);
        let fired = run(&mut r, 0, 3000, |t| at(t, 380, 12, true));
        assert!(fired[0] >= 800 && fired[0] < 800 + TICK);
        assert_eq!(clamp_delay(10.0), MIN_DELAY_MS);
        assert_eq!(clamp_delay(1e9), MAX_DELAY_MS);
        assert_eq!(clamp_delay(f64::NAN), DEFAULT_DELAY_MS);
        assert_eq!(OpenMode::parse("click"), Some(OpenMode::Click));
        assert_eq!(OpenMode::parse("hover"), None);
    }

    #[test]
    fn a_bigger_system_hover_box_allows_a_bigger_wobble() {
        let mut r = RestRule::new(12, 12);
        let fired = run(&mut r, 0, 1000, |t| at(t, 380 + ((t / TICK) % 2) as i32 * 5, 12, true));
        assert_eq!(fired.len(), 1);
        let mut small = RestRule::new(4, 4);
        assert!(run(&mut small, 0, 1000, |t| at(t, 380 + ((t / TICK) % 2) as i32 * 5, 12, true)).is_empty());
        // A box the system couldn't give falls back to 4x4.
        assert_eq!((RestRule::new(0, -1).box_w, RestRule::new(0, -1).box_h), (DEFAULT_BOX, DEFAULT_BOX));
    }

    #[test]
    fn an_empty_hit_rect_holds_nothing() {
        let hidden = Rect::default();
        assert!(!hidden.contains(0.0, 0.0));
        let pill = Rect { x: 345.0, y: 0.0, w: 70.0, h: 38.0 };
        assert!(pill.contains(345.0, 0.0) && pill.contains(415.0, 38.0) && pill.contains(380.0, 20.0));
        assert!(!pill.contains(344.0, 10.0) && !pill.contains(380.0, 39.0) && !pill.contains(416.0, 10.0));
    }

    #[test]
    fn the_island_growing_under_a_still_pointer_does_not_open_it() {
        // The review's repro: a 760 px window, the idle pill's hit rect x 346..414, the music pill's 256..504. The
        // pointer is parked on a browser tab at (470, 12) and never moves; a song starts at 2000 and the pill
        // widens under it.
        let idle = Rect { x: 346.0, y: 0.0, w: 68.0, h: 38.0 };
        let music = Rect { x: 256.0, y: 0.0, w: 248.0, h: 38.0 };
        let mut r = RestRule::new(4, 4);
        let fired = run(&mut r, 0, 6000, |t| {
            let rect = if t < 2000 { idle } else { music };
            at(t, 470, 12, rect.contains(470.0, 12.0))
        });
        assert!(fired.is_empty(), "opened at {:?}", fired);
        // Moving onto the grown island (past the hover box) and resting there still opens it.
        let fired = run(&mut r, 6016, 7000, |t| at(t, 400, 12, true));
        assert_eq!(fired.len(), 1);
        assert!(fired[0] >= 6016 + 450, "fired at {}", fired[0]);
    }

    #[test]
    fn shrinking_and_growing_again_under_a_still_pointer_does_not_open_it() {
        // The track changes: the pill shrinks off the pointer and grows back under it.
        let mut r = RestRule::new(4, 4);
        // It opened once from the first rest; off and back on under the still pointer at 1100 opens nothing more.
        let fired = run(&mut r, 0, 3000, |t| at(t, 470, 12, !(1000..1100).contains(&t)));
        assert_eq!(fired.len(), 1);
        assert!(fired[0] < 1000, "fired at {:?}", fired);
        let mut r = RestRule::new(4, 4);
        // Arrived by moving, opened once, then the pill flickers under the still pointer: never again.
        assert!(!r.step(at(0, 300, 60, false)));
        assert_eq!(run(&mut r, 16, 600, |t| at(t, 470, 12, true)).len(), 1);
        r.panel_closed(700);
        assert!(run(&mut r, 1500, 6000, |t| at(t, 470, 12, !(2000..2200).contains(&t))).is_empty());
    }

    #[test]
    fn a_slow_pointer_crossing_the_edge_still_counts_as_moving_onto_it() {
        let mut r = RestRule::new(4, 4);
        // 1 px per sample from outside (x 340) onto the pill (edge at 346), then still at 350.
        let fired = run(&mut r, 0, 2000, |t| {
            let x = (340 + (t / TICK) as i32).min(350);
            at(t, x, 12, x >= 346)
        });
        assert_eq!(fired.len(), 1);
    }

    #[test]
    fn typing_with_the_pointer_on_the_island_does_not_open_it() {
        let mut r = RestRule::new(4, 4);
        // The pointer moved onto the island, then the owner types (a key every ~100 ms) without moving it.
        assert!(!r.step(at(0, 300, 60, false)));
        let fired = run(&mut r, 16, 3000, |t| Sample { typing: (t / TICK) % 6 == 0, ..at(t, 380, 6, true) });
        assert!(fired.is_empty(), "opened at {:?}", fired);
        // A pause in the typing doesn't open it either: the pointer must move first.
        assert!(run(&mut r, 3016, 6000, |t| at(t, 380, 6, true)).is_empty());
        let fired = run(&mut r, 6016, 7000, |t| at(t, 390, 12, true));
        assert_eq!(fired.len(), 1);
    }

    #[test]
    fn key_watch_tells_keys_from_pointer_moves() {
        let mut k = KeyWatch::default();
        assert!(!k.typed(100, 10, 10)); // the first look has nothing to compare with
        assert!(!k.typed(100, 10, 10)); // no input at all
        assert!(!k.typed(150, 12, 10)); // the pointer moved
        assert!(k.typed(180, 12, 10)); // input, pointer still: a key
        assert!(!k.typed(180, 12, 10));
        assert!(!k.typed(u32::MAX, 12, 11)); // moved (the tick wraps after 49 days)
        assert!(k.typed(5, 12, 11));
    }
}
