import "./globals";
import Alpine from "@alpinejs/csp";
import htmx from "htmx.org";
import { components } from "./components";

htmx.config.allowEval = false;
htmx.config.includeIndicatorStyles = false;
htmx.config.defaultSwapStyle = "innerHTML";
// A form with errors comes back with status 422 and has to be shown.
htmx.config.responseHandling = [
  { code: "204", swap: false },
  { code: "[23]..", swap: true },
  { code: "422", swap: true },
  { code: "[45]..", swap: false, error: true },
];

document.addEventListener("htmx:configRequest", (event) => {
  const token = document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content;
  const detail = (event as CustomEvent<{ headers: Record<string, string> }>).detail;
  if (token) detail.headers["X-CSRFToken"] = token;
});

function toast(text: string, kind: string): void {
  window.dispatchEvent(new CustomEvent("notify", { detail: { text, kind } }));
}

document.addEventListener("toast", (event) => {
  const { text, kind } = (event as CustomEvent<{ text: string; kind: string }>).detail;
  toast(text, kind);
});
document.addEventListener("htmx:responseError", (event) => {
  const { xhr } = (event as CustomEvent<{ xhr: XMLHttpRequest }>).detail;
  toast(
    xhr.status === 403
      ? "Your role does not allow this."
      : "The server could not do this. Nothing was changed. Try again.",
    "error",
  );
});
document.addEventListener("htmx:sendError", () => {
  toast("The server cannot be reached. Check the connection and try again.", "error");
});

/** Charts and the scanner are large, so they load only on the pages that need them. */
async function enhance(root: ParentNode): Promise<void> {
  const charts = [...root.querySelectorAll<HTMLElement>("[data-chart]")];
  if (charts.length > 0) {
    const { draw } = await import("./charts");
    for (const element of charts) draw(element);
  }
}

/** A table wider than the screen can also be scrolled with the arrow keys. */
function reachable(): void {
  for (const area of document.querySelectorAll<HTMLElement>(".scroll-x")) {
    if (area.scrollWidth > area.clientWidth) area.tabIndex = 0;
    else area.removeAttribute("tabindex");
  }
}
window.addEventListener("resize", reachable);

document.addEventListener("htmx:load", (event) => {
  reachable();
  void enhance((event as CustomEvent<{ elt: HTMLElement }>).detail.elt.parentElement ?? document);
});

components(Alpine);
Alpine.start();
void enhance(document);
reachable();

declare global {
  interface Window {
    htmx: typeof htmx;
  }
}
window.htmx = htmx;
