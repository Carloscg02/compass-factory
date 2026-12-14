import type { ArtifactItem } from "@/api/types";

export function MediaCaption({ artifact }: { artifact: ArtifactItem }) {
  if (!artifact.diagnostic && artifact.sha256 && !artifact.build_digest) return null;
  return (
    <span className="flex flex-wrap gap-x-3 gap-y-1 text-meta text-text-secondary">
      {artifact.diagnostic && <span className="font-medium text-text-primary">Diagnóstico</span>}
      {!artifact.sha256 && <span>Histórico sin huella</span>}
      {artifact.build_digest && (
        <span className="num font-mono" title={artifact.build_digest}>
          Build {artifact.build_digest.slice(0, 12)}
        </span>
      )}
    </span>
  );
}
