// Inside the desktop window (pywebview injects `window.pywebview`), switch off browser behaviour
// that has no place in an app: the Back/Refresh/Inspect context menu, F5/Ctrl+R reload, print, save page,
// and a middle or Ctrl/Shift click opening a link in a new window (it starts autoscroll instead, as in a native Windows app).
import { scroller } from "./scroll";

type PyWindow = Window & { pywebview?: unknown };

const DEAD = 12; // px around the anchor that don't scroll

/** The nearest element under `t` that scrolls along an axis, else the page. */
function scrollableAt(t: Element | null, axis: "x" | "y"): HTMLElement {
  for (let e = t as HTMLElement | null; e && e !== document.body; e = e.parentElement) {
    const s = getComputedStyle(e);
    const room = axis === "y" ? e.scrollHeight > e.clientHeight : e.scrollWidth > e.clientWidth;
    if (room && /auto|scroll/.test(axis === "y" ? s.overflowY : s.overflowX)) return e;
  }
  return scroller();
}

// Middle-button autoscroll: hold and drag to scroll, release to stop; or click once and it keeps going until the next
// click, Esc or the wheel. Speed grows with the distance from where the button went down.
function autoscroll() {
  let on = false, sticky = false, frame = 0, last = 0;
  let ox = 0, oy = 0, mx = 0, my = 0;
  let ex = scroller(), ey = scroller();

  const speed = (d: number) => (Math.abs(d) <= DEAD ? 0 : Math.sign(d) * ((Math.abs(d) - DEAD) / 8) ** 1.6); // px per 60 Hz frame
  const tick = (now: number) => {
    const f = Math.min((now - last) / (1000 / 60), 4);
    last = now;
    ex.scrollLeft += speed(mx - ox) * f;
    ey.scrollTop += speed(my - oy) * f;
    frame = requestAnimationFrame(tick);
  };
  const stop = () => {
    on = sticky = false;
    cancelAnimationFrame(frame);
    delete document.documentElement.dataset.autoscroll;
  };
  const swallowClick = () => window.addEventListener("click", (e) => (e.preventDefault(), e.stopPropagation()), { capture: true, once: true });

  window.addEventListener("mousedown", (e) => {
    if (on) {
      // any click ends sticky autoscroll and does nothing else
      e.preventDefault();
      e.stopPropagation();
      if (e.button === 0) swallowClick();
      return stop();
    }
    if (e.button !== 1) return;
    if ((e.target as Element).closest("input, textarea, [contenteditable='true']")) return;
    e.preventDefault(); // no new window, no browser autoscroll
    const t = e.target as Element;
    ex = scrollableAt(t, "x");
    ey = scrollableAt(t, "y");
    ox = mx = e.clientX;
    oy = my = e.clientY;
    on = true;
    document.documentElement.dataset.autoscroll = "";
    last = performance.now();
    frame = requestAnimationFrame(tick);
  }, true);
  window.addEventListener("mousemove", (e) => ((mx = e.clientX), (my = e.clientY)), { passive: true });
  window.addEventListener("mouseup", (e) => {
    if (!on || e.button !== 1) return;
    if (sticky || Math.hypot(mx - ox, my - oy) > DEAD) stop();
    else sticky = true; // a click without a drag: keep scrolling until the next click
  }, true);
  window.addEventListener("keydown", (e) => on && e.key === "Escape" && (e.preventDefault(), stop()), true);
  window.addEventListener("wheel", () => on && stop(), { capture: true, passive: true });
  window.addEventListener("blur", stop);
  // a middle click on a link would open it in a new window
  window.addEventListener("auxclick", (e) => e.button === 1 && e.preventDefault(), true);
  // Ctrl/Shift+click (or Enter) on a link would open a new window too: open it in place, like a plain click
  window.addEventListener("click", (e) => {
    const a = (e.target as Element).closest?.("a[href]");
    if (!a || !(e.ctrlKey || e.shiftKey || e.metaKey)) return;
    e.preventDefault();
    e.stopPropagation();
    (a as HTMLElement).click(); // a fresh click without the modifiers, which the router handles
  }, true);
}

function enable() {
  document.documentElement.dataset.desktop = "1";
  autoscroll();
  window.addEventListener("contextmenu", (e) => {
    const t = e.target as HTMLElement;
    const editing = t.closest("input, textarea, [contenteditable='true']");
    if (!editing && !window.getSelection()?.toString()) e.preventDefault();
  });
  window.addEventListener("keydown", (e) => {
    const k = e.key.toLowerCase();
    const mod = e.ctrlKey || e.metaKey;
    if (e.key === "F5" || (mod && ["r", "p", "s", "u"].includes(k))) e.preventDefault();
  });
  window.addEventListener("dragstart", (e) => {
    if ((e.target as HTMLElement).closest?.("a, img")) e.preventDefault();
  });
}

export function installDesktopBehaviour() {
  if ((window as PyWindow).pywebview) enable();
  else window.addEventListener("pywebviewready", enable, { once: true });
}
