import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useRegisterSW } from "virtual:pwa-register/react";
import { Button } from "@/ui/Button";

/** What is sticky or fixed at the top of the screen starts below the strip: see `app.css`. */
const HEIGHT = "--update-bar";

export function PwaUpdateBanner() {
  const [registration, setRegistration] = useState<ServiceWorkerRegistration>();
  const strip = useRef<HTMLDivElement>(null);
  const {
    needRefresh: [needRefresh],
    updateServiceWorker,
  } = useRegisterSW({ onRegisteredSW: (_url, found) => setRegistration(found) });

  // The browser should look each time the app is loaded, but an iPhone may not do it even when it
  // is opened anew, and going back to it loads nothing. So it is always asked for.
  useEffect(() => {
    if (!registration) return;
    const look = () => {
      // Without network it fails: it is looked at again the next time.
      if (document.visibilityState === "visible") registration.update().catch(() => undefined);
    };
    look();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [registration]);

  useLayoutEffect(() => {
    if (!needRefresh) return;
    const root = document.documentElement;
    const measure = () => root.style.setProperty(HEIGHT, `${strip.current?.offsetHeight ?? 0}px`);
    measure();
    window.addEventListener("resize", measure);
    return () => {
      window.removeEventListener("resize", measure);
      root.style.removeProperty(HEIGHT);
    };
  }, [needRefresh]);

  if (!needRefresh) {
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
        <Button variant="secondary" size="sm" onClick={() => void updateServiceWorker(true)}>
          Recargar
        </Button>
      </div>
    </div>
  );
}
