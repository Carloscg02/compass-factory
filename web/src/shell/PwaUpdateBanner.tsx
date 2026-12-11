import { useRegisterSW } from "virtual:pwa-register/react";
import { Button } from "@/ui/Button";

export function PwaUpdateBanner() {
  const {
    needRefresh: [needRefresh],
    updateServiceWorker,
  } = useRegisterSW();

  if (!needRefresh) {
    return null;
  }

  return (
    <div
      role="status"
      className="flex items-center justify-between gap-3 border-b border-border-subtle bg-surface-subtle px-4 py-2 pt-safe pl-safe pr-safe text-dense text-text-primary lg:px-6"
    >
      <span>Nueva versión disponible</span>
      <Button variant="secondary" size="sm" onClick={() => void updateServiceWorker(true)}>
        Recargar
      </Button>
    </div>
  );
}
