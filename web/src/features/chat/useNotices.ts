import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { chatApi, chatErrorMessage, chatKeys, useChatMeta } from "./api";

/**
 * `hidden`: this server cannot send them. `install`: an iPhone only has them on the home screen.
 * `old`: and only since iOS 16.4.
 * `update`: the version that is open cannot show them yet.
 */
export type NoticesState = "hidden" | "unsupported" | "install" | "old" | "update" | "blocked" | "off" | "on";

const INSTALL_MS = 10_000;

const isApple = () =>
  /iPhone|iPad|iPod/.test(navigator.userAgent) ||
  // An iPad says it is a Mac.
  (navigator.userAgent.includes("Macintosh") && navigator.maxTouchPoints > 1);

const sameKey = (subscription: PushSubscription, key: string) => {
  const used = subscription.options.applicationServerKey;
  if (!used) return true;
  const text = btoa(String.fromCharCode(...new Uint8Array(used)));
  return text.replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "") === key;
};

async function look(key: string): Promise<{ state: NoticesState; subscription?: PushSubscription }> {
  if (!("serviceWorker" in navigator && "PushManager" in window && "Notification" in window)) {
    if (!isApple()) return { state: "unsupported" };
    return { state: (navigator as { standalone?: boolean }).standalone ? "old" : "install" };
  }
  if (Notification.permission === "denied") return { state: "blocked" };
  // On the first visit it is still being installed.
  const later = new Promise<undefined>((resolve) => setTimeout(resolve, INSTALL_MS));
  const registration = await Promise.race([navigator.serviceWorker.ready, later]);
  if (!registration) return { state: "unsupported" };
  const subscription = await registration.pushManager.getSubscription();
  if (Notification.permission === "granted" && subscription && sameKey(subscription, key)) {
    return { state: "on", subscription };
  }
  return { state: registration.waiting ? "update" : "off" };
}

/** Whether this device is told when an answer is ready, and how to change it. */
export function useNotices() {
  const key = useChatMeta().data?.push_key;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Looked at again on return: the permission is changed outside the page.
  const { data, isError, refetch } = useQuery({
    queryKey: chatKeys.notices(key ?? ""),
    queryFn: async () => {
      const { state, subscription } = await look(key ?? "");
      // The server may have forgotten this device. If it cannot be told now, next time will do.
      if (subscription) await chatApi.device(subscription.endpoint, { enabled: true }).catch(() => undefined);
      return state;
    },
    enabled: Boolean(key),
    refetchOnWindowFocus: "always",
    retry: false,
  });

  const attempt = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (reason) {
      // What a browser says when it cannot reach the service of its maker.
      const unreachable = reason instanceof DOMException;
      setError(unreachable ? "No se pudo completar. Comprueba la conexión e inténtalo otra vez." : chatErrorMessage(reason));
    }
    await refetch();
    setBusy(false);
  };

  const enable = () =>
    attempt(async () => {
      // First of all: a browser only asks right after a tap.
      if (!key || (await Notification.requestPermission()) !== "granted") return;
      const { pushManager } = await navigator.serviceWorker.ready;
      await (await pushManager.getSubscription())?.unsubscribe();
      const subscription = await pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      try {
        await chatApi.device(subscription.endpoint, { enabled: true, test: true });
      } catch (reason) {
        await subscription.unsubscribe();
        throw reason;
      }
    });

  const disable = () =>
    attempt(async () => {
      const { pushManager } = await navigator.serviceWorker.ready;
      const subscription = await pushManager.getSubscription();
      if (!subscription) return;
      await subscription.unsubscribe();
      // Without its subscription nothing arrives, whether the server knows it or not.
      await chatApi.device(subscription.endpoint, { enabled: false }).catch(() => undefined);
    });

  const state: NoticesState = !key ? "hidden" : isError ? "unsupported" : (data ?? "hidden");
  return { state, busy, error, enable, disable };
}
