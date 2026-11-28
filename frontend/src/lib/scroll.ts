// Page scroll memory: going back (the back pill, the mouse's back button) returns to where the page was left.

/** The element the page scrolls in: the body in the desktop window, the document in a browser. */
export const scroller = (): HTMLElement =>
  document.documentElement.dataset.desktop ? document.body : ((document.scrollingElement as HTMLElement | null) ?? document.documentElement);

const saved = new Map<string, number>(); // history entry key -> scrollTop
let currentKey = "";
let currentPath = "";
let cancel = () => {};

window.addEventListener("scroll", () => saved.set(currentKey, scroller().scrollTop), { capture: true, passive: true });

const USER = ["wheel", "pointerdown", "keydown", "touchstart"] as const;

/** Call on every location change, before paint. A new page starts at the top; a page returned to gets its place back. */
export function onLocation(key: string, path: string, pop: boolean) {
  currentKey = key;
  if (path === currentPath) return; // a query-string change (filters, ?log=) keeps the scroll
  currentPath = path;
  cancel();
  const el = scroller();
  const top = pop ? (saved.get(key) ?? 0) : 0;
  el.scrollTop = top;
  if (!top) return;
  // the page may still be filling in (route chunk, cached queries), so keep placing it until it's tall enough,
  // giving up after 1.5 s or as soon as the user scrolls, clicks or types
  const t0 = performance.now();
  let frame = 0;
  const stop = () => {
    cancelAnimationFrame(frame);
    for (const ev of USER) window.removeEventListener(ev, stop, true);
  };
  const tick = () => {
    el.scrollTop = top;
    if (Math.abs(el.scrollTop - top) > 1 && performance.now() - t0 < 1500) frame = requestAnimationFrame(tick);
    else stop();
  };
  for (const ev of USER) window.addEventListener(ev, stop, { capture: true, passive: true });
  frame = requestAnimationFrame(tick);
  cancel = stop;
}
