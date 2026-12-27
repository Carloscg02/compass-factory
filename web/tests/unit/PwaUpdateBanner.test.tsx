import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { server } from "./msw/server";

class Worker extends EventTarget {
  state = "installing";
  postMessage = vi.fn();
  becomes(state: string) {
    this.state = state;
    act(() => void this.dispatchEvent(new Event("statechange")));
  }
}
const update = vi.fn<() => Promise<void>>();
const registration: { update: typeof update; installing: Worker | null; waiting: Worker | null } = {
  update,
  installing: null,
  waiting: null,
};

vi.mock("virtual:pwa-register/react", () => ({
  useRegisterSW: (given: { onRegisteredSW: (url: string, found: unknown) => void }) => {
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(() => given.onRegisteredSW("/sw.js", registration), []);
  },
}));

import { PwaUpdateBanner } from "@/shell/PwaUpdateBanner";

const button = () => screen.queryByRole("button", { name: "Recargar" });
const comeBack = () => act(() => document.dispatchEvent(new Event("visibilitychange")));
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 50)));

/** The files of the page that the server has, and those that its worker lists. */
function serves(files: string[], listed = files) {
  const tags = files.map((url) => (url.endsWith("css") ? `<link href="/${url}">` : `<script src="/${url}">`));
  server.use(
    http.get("/", () => HttpResponse.text(tags.join(""))),
    http.get("/sw.js", () => HttpResponse.text(listed.map((url) => `{url:"${url}"}`).join())),
  );
}

describe("PwaUpdateBanner", () => {
  beforeEach(() => {
    registration.installing = registration.waiting = null;
    update.mockReset().mockResolvedValue();
    serves(["assets/index-uno.js", "assets/index-uno.css"]);
    document.head.innerHTML =
      '<script type="module" src="/assets/index-uno.js"></script><link rel="stylesheet" href="/assets/index-uno.css">';
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.head.innerHTML = "";
  });

  it("asks on opening and each time the person comes back, and says nothing without another", async () => {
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
    await settle();
    expect(button()).toBeNull();
  });

  it("says nothing when the same version is installed again, each time", async () => {
    render(<PwaUpdateBanner />);
    for (let times = 0; times < 3; times += 1) {
      registration.installing = new Worker();
      comeBack();
      await settle();
      registration.waiting = registration.installing;
      registration.installing.becomes("installed");
      registration.installing = null;
      await settle();
      expect(button()).toBeNull();
    }
  });

  it.each([["index-dos.js", "index-uno.css"], ["index-uno.js", "index-dos.css"]])(
    "offers another version, with %s and %s, once it is ready, and loads it when asked",
    async (script, style) => {
      const reload = vi.fn();
      vi.stubGlobal("location", { ...window.location, reload });
      vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(61);
      serves([`assets/${script}`, `assets/${style}`]);
      // A copy of the version that is open waits since before.
      registration.waiting = new Worker();
      const next = new Worker();
      registration.installing = next;
      const { unmount } = render(<PwaUpdateBanner />);
      await settle();
      expect(button()).toBeNull();
      registration.waiting = next;
      next.becomes("installed");
      await waitFor(() => expect(button()).toBeVisible());
      const room = () => document.documentElement.style.getPropertyValue("--update-bar");
      expect(room()).toBe("61px");
      await userEvent.click(button()!);
      expect(next.postMessage).toHaveBeenCalledWith({ type: "SKIP_WAITING" });
      expect(reload).not.toHaveBeenCalled();
      next.becomes("activating");
      expect(reload).not.toHaveBeenCalled();
      next.becomes("activated");
      expect(reload).toHaveBeenCalledTimes(1);
      unmount();
      expect(room()).toBe("");
    },
  );

  it.each([["index-uno.js"], ["index-dos.js"]])(
    "says nothing with an old worker kept on the way, when the server has %s",
    async (script) => {
      serves([`assets/${script}`], ["assets/index-cero.js"]);
      render(<PwaUpdateBanner />);
      await settle();
      expect(button()).toBeNull();
    },
  );

  it("loads the page at once when another one has already accepted the version", async () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    serves(["assets/index-dos.js"]);
    render(<PwaUpdateBanner />);
    await waitFor(() => expect(button()).toBeVisible());
    await userEvent.click(button()!);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("says nothing while it cannot be brought, and looks again on coming back", async () => {
    serves(["assets/index-dos.js"]);
    update.mockRejectedValueOnce(new Error("sin red"));
    render(<PwaUpdateBanner />);
    await settle();
    expect(button()).toBeNull();
    const broken = new Worker();
    registration.installing = broken;
    comeBack();
    await settle();
    broken.becomes("redundant");
    await settle();
    expect(button()).toBeNull();
    registration.installing = null;
    server.use(http.get("/sw.js", () => HttpResponse.error()));
    comeBack();
    await settle();
    expect(button()).toBeNull();
    serves(["assets/index-dos.js"]);
    comeBack();
    await waitFor(() => expect(button()).toBeVisible());
  });
});
