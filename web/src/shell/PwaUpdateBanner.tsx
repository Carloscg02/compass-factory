import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useRegisterSW } from "virtual:pwa-register/react";
import { Button } from "@/ui/Button";

/** What is sticky or fixed at the top of the screen starts below the strip: see `app.css`. */
const HEIGHT = "--update-bar";

/** What the server says now, without what this device keeps. */
async function ask(path: string): Promise<string> {
  const response = await fetch(path, { cache: "no-store" });
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.text();
}

/** Whether the server has another page than the one that is open, and the worker that brings it. */
async function isAnother(): Promise<boolean> {
  const open = [...document.querySelectorAll("script[src], link[rel=stylesheet][href]")]
    .map((tag) => tag.getAttribute("src") ?? tag.getAttribute("href") ?? "")
    .filter((path) => path.startsWith("/assets/"));
  // With something after it the worker does not answer with the page that it keeps.
  const [page, worker] = await Promise.all([ask("/?now"), ask("/sw.js")]);
  const theirs = [...page.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((found) => found[1]);
  // A cache on the way, as that of Cloudflare, may give an old worker for hours. To load again
  // would change nothing, and it would be offered for ever.
  if (!theirs.every((path) => worker.includes(path.slice(1)))) return false;
  return open.some((path) => !theirs.includes(path));
}

/** Get what the server has now, until it is ready to be used. */
async function bring(registration: ServiceWorkerRegistration): Promise<boolean> {
  await registration.update();
  const worker = registration.installing;
  if (!worker) return true;
  return new Promise((resolve) => {
    const look = () => {
      if (worker.state !== "installing") resolve(worker.state !== "redundant");
    };
    worker.addEventListener("statechange", look);
    look();
  });
}

/**
 * That the browser has a version waiting proves nothing: an iPhone may install the same one again
 * each time it is opened, and the one that waits may be older than that of the server. So what
 * counts is whether the page that is open is the one of the server.
 */
export function PwaUpdateBanner() {
  const [registration, setRegistration] = useState<ServiceWorkerRegistration>();
  const [found, setFound] = useState(false);
  const strip = useRef<HTMLDivElement>(null);
  useRegisterSW({
    onRegisteredSW: (_url, known) => setRegistration(known),
    // Without this the page is loaded again also when nobody has asked for it.
    onNeedReload: () => undefined,
  });

  // The browser should look each time the app is loaded, but an iPhone may not do it even when it
  // is opened anew, and going back to it loads nothing. So it is always asked for.
  useEffect(() => {
    if (!registration) return;
    let gone = false;
    const look = async () => {
      if (document.visibilityState !== "visible") return;
      // Not before it is ready: the button would open again the same page.
      if ((await bring(registration)) && (await isAnother()) && !gone) setFound(true);
    };
    // Without network it fails: it is looked at again the next time.
    const back = () => void look().catch(() => undefined);
    back();
    document.addEventListener("visibilitychange", back);
    return () => {
      gone = true;
      document.removeEventListener("visibilitychange", back);
    };
  }, [registration]);

  useLayoutEffect(() => {
    if (!found) return;
    const root = document.documentElement;
    const measure = () => root.style.setProperty(HEIGHT, `${strip.current?.offsetHeight ?? 0}px`);
    measure();
    window.addEventListener("resize", measure);
    return () => {
      window.removeEventListener("resize", measure);
      root.style.removeProperty(HEIGHT);
    };
  }, [found]);

  function reload() {
    const waiting = registration?.waiting;
    // Another page of kband may have already accepted it.
    if (!waiting) return window.location.reload();
    // Not `controllerchange`: a page loaded by force has no worker, and would not be told.
    waiting.addEventListener("statechange", () => {
      if (waiting.state === "activated") window.location.reload();
    });
    waiting.postMessage({ type: "SKIP_WAITING" });
  }

  if (!found) {
    return null;
  }

  return (
    <div
      ref={strip}
      role="status"
      className="sticky top-0 z-40 border-b border-border-subtle bg-surface-subtle pt-safe pr-safe pl-safe"
    >
      <div className="flex items-center justify-between gap-3 px-4 py-2 text-dense text-text-primary lg:px-6">
        <span>Nueva versión disponible</span>
        <Button variant="secondary" size="sm" onClick={reload}>
          Recargar
        </Button>
      </div>
    </div>
  );
}
