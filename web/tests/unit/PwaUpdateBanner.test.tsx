import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const updateServiceWorkerMock = vi.fn<() => Promise<void>>();
let mockNeedRefresh = false;

vi.mock("virtual:pwa-register/react", () => ({
  useRegisterSW: () => ({
    needRefresh: [mockNeedRefresh, vi.fn()],
    offlineReady: [false, vi.fn()],
    updateServiceWorker: updateServiceWorkerMock,
  }),
}));

import { PwaUpdateBanner } from "@/shell/PwaUpdateBanner";

describe("PwaUpdateBanner", () => {
  beforeEach(() => {
    mockNeedRefresh = false;
    updateServiceWorkerMock.mockReset();
    updateServiceWorkerMock.mockResolvedValue();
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
});
