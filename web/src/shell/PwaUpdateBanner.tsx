import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useRegisterSW } from "virtual:pwa-register/react";
import { Button } from "@/ui/Button";

/** What is sticky or fixed at the top of the screen starts below the strip: see `app.css`. */
const HEIGHT = "--update-bar";

/**
 * Whether the server has another version than the one that is open. An iPhone may install the same
 * one again each time it is opened, so that the browser has one waiting proves nothing. Without
 * network, null.
 */
async function isAnother(): Promise<boolean | null> {
  const open = [...document.querySelectorAll("script[src], link[rel=stylesheet][href]")]
    .map((tag) => tag.getAttribute("src") ?? tag.getAttribute("href") ?? "")
    .filter((path) => path.startsWith("/assets/"));
  try {
    const response = await fetch("/sw.js", { cache: "no-store" });
    if (!response.ok) return null;
    const listed = await response.text();
    return open.some((path) => !listed.includes(path.slice(1)));
  } catch {
    return null;
  }
}

export function PwaUpdateBanner() {
  const [registration, setRegistration] = useState<ServiceWorkerRegistration>();
  const [found, setFound] = useState(false);
  const strip = useRef<HTMLDivElement>(null);
  const accepted = useRef(false);
  // Each time that there may be one waiting.
  const [looks, setLooks] = useState(0);
  const { updateServiceWorker } = useRegisterSW({
    onNeedRefresh: () => setLooks((before) => before + 1),
    onRegisteredSW: (_url, known) => setRegistration(known),
    // Without this the page is loaded again also when nobody has asked for it.
    onNeedReload: () => {
      if (accepted.current) window.location.reload();
    },
  });

  // The browser should look each time the app is loaded, but an iPhone may not do it even when it
  // is opened anew, and going back to it loads nothing. So it is always asked for.
  useEffect(() => {
    if (!registration) return;
    const look = () => {
      if (document.visibilityState !== "visible") return;
      // Without network it fails: it is looked at again the next time.
      registration.update().catch(() => undefined);
      setLooks((before) => before + 1);
    };
    look();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [registration]);

  // Apart from the above: asking again here could install it again, and so for ever.
  useEffect(() => {
    if (!registration?.waiting) return;
    let gone = false;
    void isAnother().then((another) => {
      if (gone) return;
      if (another) setFound(true);
      // The same one again: it takes the place of the other without a word.
      else if (another === false) void updateServiceWorker(false);
    });
    return () => {
      gone = true;
    };
  }, [registration, looks, updateServiceWorker]);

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
    accepted.current = true;
    if (registration?.waiting) void updateServiceWorker(true);
    else window.location.reload(); // Another page of kband has already accepted it.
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
