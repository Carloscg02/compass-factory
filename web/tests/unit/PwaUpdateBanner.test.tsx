import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { server } from "./msw/server";

interface Options {
  onRegisteredSW: (url: string, found: unknown) => void;
  onNeedRefresh: () => void;
  onNeedReload: () => void;
}
const updateServiceWorker = vi.fn<(reload?: boolean) => Promise<void>>();
const update = vi.fn<() => Promise<void>>();
const registration: { update: typeof update; waiting: object | null } = { update, waiting: null };
let options: Options;

vi.mock("virtual:pwa-register/react", () => ({
  useRegisterSW: (given: Options) => {
    options = given;
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(() => given.onRegisteredSW("/sw.js", registration), []);
    return { updateServiceWorker };
  },
}));

import { PwaUpdateBanner } from "@/shell/PwaUpdateBanner";

const button = () => screen.queryByRole("button", { name: "Recargar" });
const comeBack = () => act(() => document.dispatchEvent(new Event("visibilitychange")));
let asked: number;

function serves(...files: string[]) {
  server.use(
    http.get("/sw.js", () => {
      asked += 1;
      return HttpResponse.text(files.map((url) => `{url:"${url}"}`).join());
    }),
  );
}
/** The browser has installed one, that waits for the other to go. */
function install() {
  registration.waiting = {};
  act(() => options.onNeedRefresh());
}

describe("PwaUpdateBanner", () => {
  beforeEach(() => {
    asked = 0;
    registration.waiting = null;
    updateServiceWorker.mockReset().mockResolvedValue();
    update.mockReset().mockRejectedValue(new Error("sin red"));
    document.head.innerHTML =
      '<script type="module" src="/assets/index-uno.js"></script><link rel="stylesheet" href="/assets/index-uno.css">';
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.head.innerHTML = "";
  });

  it("says nothing when there is no other, and asks on opening and each time the person comes back", () => {
    const visible = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const { unmount } = render(<PwaUpdateBanner />);
    comeBack();
    expect(update).not.toHaveBeenCalled();
    visible.mockReturnValue("visible");
    comeBack();
    comeBack();
    expect(update).toHaveBeenCalledTimes(2);
    unmount();
    comeBack();
    expect(update).toHaveBeenCalledTimes(2);
    render(<PwaUpdateBanner />);
    expect(update).toHaveBeenCalledTimes(3);
    expect(button()).toBeNull();
  });

  it.each([["index-dos.js", "index-uno.css"], ["index-uno.js", "index-dos.css"]])(
    "offers another version, with %s and %s, and loads it when asked",
    async (script, style) => {
      serves(`assets/${script}`, `assets/${style}`);
      const { unmount } = render(<PwaUpdateBanner />);
      vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(61);
      install();
      await waitFor(() => expect(button()).toBeVisible());
      const room = () => document.documentElement.style.getPropertyValue("--update-bar");
      expect(room()).toBe("61px");
      expect(updateServiceWorker).not.toHaveBeenCalled();
      await userEvent.click(button()!);
      expect(updateServiceWorker).toHaveBeenCalledWith(true);
      unmount();
      expect(room()).toBe("");
    },
  );

  it("says nothing when the same version is installed again, each time", async () => {
    serves("assets/index-uno.js", "assets/index-uno.css");
    render(<PwaUpdateBanner />);
    for (const times of [1, 2]) {
      install();
      await waitFor(() => expect(updateServiceWorker).toHaveBeenCalledTimes(times));
    }
    expect(updateServiceWorker).toHaveBeenCalledWith(false);
    expect(button()).toBeNull();
    // To ask here again could install it again, and so for ever.
    expect(update).toHaveBeenCalledTimes(1);
  });

  it("waits to know it, without network", async () => {
    server.use(http.get("/sw.js", () => HttpResponse.error()));
    render(<PwaUpdateBanner />);
    install();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(button()).toBeNull();
    expect(updateServiceWorker).not.toHaveBeenCalled();
    serves("assets/index-dos.js");
    comeBack();
    await waitFor(() => expect(button()).toBeVisible());
    expect(asked).toBe(1);
  });
});
