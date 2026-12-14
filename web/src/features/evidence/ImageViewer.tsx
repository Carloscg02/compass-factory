import { useRef, useState, type PointerEvent } from "react";
import { artifactUrl } from "@/api/endpoints";
import type { ArtifactItem } from "@/api/types";
import { Sheet } from "@/ui/Sheet";
import { MediaCaption } from "./MediaCaption";
import { MediaPreview } from "./MediaPreview";

const SWIPE_CLOSE_THRESHOLD = 80;

/**
 * Fullscreen media viewer built on `Sheet variant="fullscreen"` with Esc,
 * close button, and vertical swipe-down gesture support.
 */
export function ImageViewer({
  taskId,
  artifact,
  onClose,
}: {
  taskId: string;
  artifact: ArtifactItem | null;
  onClose: () => void;
}) {
  const startYRef = useRef<number | null>(null);
  const [dragOffsetY, setDragOffsetY] = useState(0);

  const handlePointerDown = (event: PointerEvent<HTMLDivElement>) => {
    startYRef.current = event.clientY;
    setDragOffsetY(0);
  };

  const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (startYRef.current === null) return;
    const delta = event.clientY - startYRef.current;
    if (delta > 0) {
      setDragOffsetY(delta);
    }
  };

  const finishSwipe = (event: PointerEvent<HTMLDivElement>) => {
    if (startYRef.current === null) return;
    const delta = event.clientY - startYRef.current;
    startYRef.current = null;
    setDragOffsetY(0);
    if (delta > SWIPE_CLOSE_THRESHOLD) {
      onClose();
    }
  };

  return (
    <Sheet
      variant="fullscreen"
      open={artifact !== null}
      onClose={onClose}
      title={artifact?.path ?? "Imagen"}
      description={artifact && <MediaCaption artifact={artifact} />}
    >
      {artifact && (
        <div
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={finishSwipe}
          onPointerCancel={() => {
            startYRef.current = null;
            setDragOffsetY(0);
          }}
          style={dragOffsetY > 0 ? { transform: `translateY(${dragOffsetY}px)` } : undefined}
          className="flex h-full min-h-0 w-full items-center justify-center bg-surface p-4 transition-transform duration-150 ease-kb lg:p-6"
        >
          <MediaPreview>
            {(onError) => (
              <img
                onError={onError}
                src={artifactUrl(taskId, artifact.path, artifact.sha256)}
                alt={artifact.path}
                className="max-h-full max-w-full rounded-control border border-border-strong object-contain"
              />
            )}
          </MediaPreview>
        </div>
      )}
    </Sheet>
  );
}
