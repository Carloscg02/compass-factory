import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const updateServiceWorkerMock = vi.fn<() => Promise<void>>();
let mockNeedRefresh = false;
const update = vi.fn<() => Promise<void>>();
const registration = { update };

vi.mock("virtual:pwa-register/react", () => ({
  useRegisterSW: ({ onRegisteredSW }: { onRegisteredSW: (url: string, found: unknown) => void }) => {
    useEffect(() => onRegisteredSW("/sw.js", registration), [onRegisteredSW]);
    return {
    needRefresh: [mockNeedRefresh, vi.fn()],
    offlineReady: [false, vi.fn()],
    updateServiceWorker: updateServiceWorkerMock,
    };
  },
}));

import { PwaUpdateBanner } from "@/shell/PwaUpdateBanner";

describe("PwaUpdateBanner", () => {
  beforeEach(() => {
    mockNeedRefresh = false;
    updateServiceWorkerMock.mockReset();
    updateServiceWorkerMock.mockResolvedValue();
    update.mockReset();
    update.mockRejectedValue(new Error("sin red"));
  });

  it("renders nothing when no update is pending", () => {
    const { container } = render(<PwaUpdateBanner />);
    expect(container).toBeEmptyDOMElement();
  });

  it("renders discrete reload strip when needRefresh is true and calls updateServiceWorker(true)", async () => {
    mockNeedRefresh = true;
    const user = userEvent.setup();
    render(<PwaUpdateBanner />);

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Nueva versión disponible");

    const reloadButton = screen.getByRole("button", { name: "Recargar" });
    await user.click(reloadButton);

    expect(updateServiceWorkerMock).toHaveBeenCalledTimes(1);
    expect(updateServiceWorkerMock).toHaveBeenCalledWith(true);
  });

  it("looks for a new version on opening and each time the person comes back, and without network nothing breaks", () => {
    const visible = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const hidden = render(<PwaUpdateBanner />);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(update).not.toHaveBeenCalled();
    hidden.unmount();
    visible.mockReturnValue("visible");
    const { unmount } = render(<PwaUpdateBanner />);
    expect(update).toHaveBeenCalledTimes(1);
    document.dispatchEvent(new Event("visibilitychange"));
    document.dispatchEvent(new Event("visibilitychange"));
    expect(update).toHaveBeenCalledTimes(3);
    unmount();
    document.dispatchEvent(new Event("visibilitychange"));
    expect(update).toHaveBeenCalledTimes(3);
    visible.mockRestore();
  });

  it("makes room for the strip only while it is there", () => {
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(61);
    mockNeedRefresh = true;
    const { unmount } = render(<PwaUpdateBanner />);
    const room = () => document.documentElement.style.getPropertyValue("--update-bar");
    expect(room()).toBe("61px");
    unmount();
    expect(room()).toBe("");
    vi.restoreAllMocks();
  });
});
