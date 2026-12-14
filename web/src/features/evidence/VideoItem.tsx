import { useMemo } from "react";
import { artifactUrl } from "@/api/endpoints";
import type { ArtifactItem } from "@/api/types";
import { MediaCaption } from "./MediaCaption";
import { MediaPreview } from "./MediaPreview";

function isWebmArtifact(artifact: ArtifactItem): boolean {
  const lower = artifact.path.toLowerCase();
  return lower.endsWith(".webm") || artifact.mime_type === "video/webm";
}

function canPlayWebm(): boolean {
  if (typeof document === "undefined") return true;
  const video = document.createElement("video");
  if (typeof video.canPlayType !== "function") return true;
  return video.canPlayType("video/webm") !== "";
}

/**
 * Inline video player using same-origin `/api/tasks/{id}/artifacts/{path}`
 * (HTTP Range 206 supported by the server), with WebM capability fallback.
 */
export function VideoItem({ taskId, artifact }: { taskId: string; artifact: ArtifactItem }) {
  const src = artifactUrl(taskId, artifact.path, artifact.sha256);
  const webmSupported = useMemo(() => {
    if (!isWebmArtifact(artifact)) return true;
    return canPlayWebm();
  }, [artifact]);

  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div className="flex min-w-0 items-center justify-between gap-2 text-meta">
        <span className="truncate font-mono text-text-secondary">{artifact.path}</span>
        {typeof artifact.size_bytes === "number" && (
          <span className="num shrink-0 font-mono text-text-muted">
            {Math.max(1, Math.round(artifact.size_bytes / 1024))} KB
          </span>
        )}
      </div>

      <MediaCaption artifact={artifact} />
      {!webmSupported ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-control border border-border-strong bg-surface-subtle px-3 py-2.5 text-dense text-text-secondary">
          <span>Formato WebM no soportado en este navegador</span>
          <a
            href={src}
            target="_blank"
            rel="noreferrer"
            className="font-mono text-meta text-text-primary underline"
          >
            Descargar archivo
          </a>
        </div>
      ) : (
        <MediaPreview>
          {(onError) => (
            <video
              onError={onError}
              controls
              playsInline
              preload="metadata"
              aria-label={artifact.path}
              src={src}
              className="w-full rounded-control border border-border-strong bg-surface-subtle"
            />
          )}
        </MediaPreview>
      )}
    </div>
  );
}
