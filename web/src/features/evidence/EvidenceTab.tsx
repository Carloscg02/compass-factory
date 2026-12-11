import { useMemo, useState } from "react";
import { artifactUrl } from "@/api/endpoints";
import type { ArtifactItem } from "@/api/types";
import { useTaskDetailContext } from "@/features/task/TaskDetailLayout";
import { useArtifacts } from "@/hooks/useTaskDetail";
import { MetaSep, Row, RowList, Section } from "@/ui/Layout";
import { EmptyState, ErrorState, SkeletonRows } from "@/ui/States";
import { SignalGlyph, SignalLabel } from "@/ui/Status";
import { ImageViewer } from "./ImageViewer";
import { VideoItem } from "./VideoItem";

const IMAGE_EXT_RE = /\.(png|webp|jpe?g|gif)$/i;
const VIDEO_EXT_RE = /\.(mp4|webm)$/i;

function isImageArtifact(item: ArtifactItem): boolean {
  return (
    IMAGE_EXT_RE.test(item.path) ||
    Boolean(item.mime_type && item.mime_type.toLowerCase().startsWith("image/"))
  );
}

function isVideoArtifact(item: ArtifactItem): boolean {
  return (
    VIDEO_EXT_RE.test(item.path) ||
    Boolean(item.mime_type && item.mime_type.toLowerCase().startsWith("video/"))
  );
}

/**
 * Task detail `Evidencias` subtab: renders `VerificationEvidence` receipt,
 * lazy image grid with fullscreen viewer, and inline `Range 206` video list.
 */
export function EvidenceTab() {
  const { detail } = useTaskDetailContext();
  const taskId = detail.task.task_id;
  const artifactsQuery = useArtifacts(taskId);
  const [viewerArtifact, setViewerArtifact] = useState<ArtifactItem | null>(null);

  const verification = detail.verification_evidence ?? detail.task.verification_evidence;

  const { images, videos } = useMemo(() => {
    const items = artifactsQuery.data?.artifacts ?? [];
    return {
      images: items.filter(isImageArtifact),
      videos: items.filter(isVideoArtifact),
    };
  }, [artifactsQuery.data]);

  if (artifactsQuery.isPending) {
    return (
      <div className="min-w-0 flex-1">
        <SkeletonRows count={3} label="Cargando evidencias" />
      </div>
    );
  }

  if (artifactsQuery.isError) {
    return (
      <div className="min-w-0 flex-1">
        <ErrorState
          title="No se pudieron cargar las evidencias"
          error={artifactsQuery.error}
          onRetry={() => void artifactsQuery.refetch()}
        />
      </div>
    );
  }

  if (!verification && images.length === 0 && videos.length === 0) {
    return (
      <div className="min-w-0 flex-1">
        <EmptyState
          title="Esta tarea aún no tiene evidencias visuales"
          description="Los recibos de verificación, capturas y vídeos aparecerán aquí."
        />
      </div>
    );
  }

  return (
    <div className="min-w-0 flex-1">
      {verification && (
        <Section
          id="evidence-receipt"
          title="Recibo de verificación"
          count={verification.checks.length}
          tone={verification.all_checks_passed ? "pass" : "fail"}
          action={
            <SignalLabel tone={verification.all_checks_passed ? "pass" : "fail"}>
              {verification.all_checks_passed ? "PASS" : "FAIL"}
            </SignalLabel>
          }
        >
          <Row
            leading={<SignalGlyph tone={verification.all_checks_passed ? "pass" : "fail"} />}
            title={`Etapa ${verification.stage_id}`}
            meta={
              <>
                {verification.risk_level && (
                  <span className="font-mono">{verification.risk_level}</span>
                )}
                {verification.risk_level && verification.exception_summary && <MetaSep />}
                {verification.exception_summary && <span>{verification.exception_summary}</span>}
              </>
            }
          />

          {verification.tampering.flagged && (
            <div
              role="alert"
              className="flex min-w-0 items-start gap-3 border-b border-border-subtle px-4 py-3 lg:px-6"
            >
              <SignalGlyph tone="fail" className="mt-1 shrink-0" />
              <div className="min-w-0 flex-1">
                <p className="text-body font-medium text-signal-fail lg:text-dense">
                  Posible manipulación de tests detectada
                </p>
                {verification.tampering.reasons.length > 0 && (
                  <p className="mt-0.5 text-meta text-text-secondary">
                    {verification.tampering.reasons.join(" · ")}
                  </p>
                )}
              </div>
            </div>
          )}

          <RowList label="Comprobaciones de verificación">
            {verification.checks.map((check, index) => (
              <li key={`${check.command}-${index}`} className="min-w-0 border-b border-border-subtle">
                <Row
                  className="border-b-0"
                  leading={<SignalGlyph tone={check.passed ? "pass" : "fail"} />}
                  title={<span className="font-mono">{check.command}</span>}
                  meta={
                    <>
                      <span className="font-mono">{check.passed ? "PASS" : "FAIL"}</span>
                      <MetaSep />
                      <span className="num font-mono">exit {check.exit_code}</span>
                    </>
                  }
                  trailing={
                    <span className="num font-mono">{check.duration_sec.toFixed(1)}s</span>
                  }
                />
                {check.error_excerpt && (
                  <pre className="mx-4 mb-3 overflow-x-auto rounded-control border border-border-strong bg-surface-subtle px-3 py-2 font-mono text-mono text-signal-fail lg:mx-6">
                    {check.error_excerpt}
                  </pre>
                )}
              </li>
            ))}
          </RowList>
        </Section>
      )}

      {images.length > 0 && (
        <Section id="evidence-images" title="Capturas" count={images.length}>
          <div className="grid grid-cols-2 gap-3 border-b border-border-subtle px-4 py-4 sm:grid-cols-3 lg:px-6">
            {images.map((art) => (
              <button
                key={art.path}
                type="button"
                aria-label={`Ampliar ${art.path}`}
                onClick={() => setViewerArtifact(art)}
                className="group flex min-w-0 flex-col overflow-hidden rounded-control border border-border-strong bg-surface-subtle text-left transition-colors duration-150 ease-kb hover:border-text-muted"
              >
                <div className="aspect-video w-full overflow-hidden bg-surface">
                  <img
                    src={artifactUrl(taskId, art.path)}
                    loading="lazy"
                    alt={art.path}
                    className="h-full w-full object-cover"
                  />
                </div>
                <span className="truncate border-t border-border-subtle px-2.5 py-1.5 font-mono text-meta text-text-secondary group-hover:text-text-primary">
                  {art.path}
                </span>
              </button>
            ))}
          </div>
        </Section>
      )}

      {videos.length > 0 && (
        <Section id="evidence-videos" title="Vídeos" count={videos.length}>
          <div className="flex min-w-0 flex-col gap-4 border-b border-border-subtle px-4 py-4 lg:px-6">
            {videos.map((art) => (
              <VideoItem key={art.path} taskId={taskId} artifact={art} />
            ))}
          </div>
        </Section>
      )}

      <ImageViewer
        taskId={taskId}
        artifact={viewerArtifact}
        onClose={() => setViewerArtifact(null)}
      />
    </div>
  );
}
