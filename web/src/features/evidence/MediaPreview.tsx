import { useState, type ReactNode } from "react";
import { Button } from "@/ui/Button";

export function MediaPreview({ children }: { children: (onError: () => void) => ReactNode }) {
  const [failed, setFailed] = useState(false);
  if (!failed) return children(() => setFailed(true));

  return (
    <div role="alert" className="flex flex-col items-center gap-2 py-3 text-center text-meta text-text-secondary">
      Archivo no disponible
      <Button size="sm" onClick={() => setFailed(false)}>Reintentar</Button>
    </div>
  );
}
