"use client";

import { StatusPill } from "@/components/status-pill";
import type { ArtifactItem } from "@/lib/workbench-types";

type ArtifactsPanelProps = {
  artifactRows: ArtifactItem[];
  onOpen?: (item: ArtifactItem) => void;
};

export function ArtifactsPanel({ artifactRows, onOpen }: ArtifactsPanelProps) {
  if (!artifactRows.length) {
    return <div className="empty-state">No artifacts for this run yet.</div>;
  }
  return (
    <div className="stack">
      {artifactRows.map((artifact) => (
        <div className="artifact-row" key={artifact.id}>
          <div>
            {onOpen ? <button className="artifact-open" type="button" onClick={() => onOpen(artifact)}>{artifact.name}</button> : <strong>{artifact.name}</strong>}
            <span>{artifact.kind}</span>
            <code>{artifact.path}</code>
          </div>
          <StatusPill status={artifact.status} />
        </div>
      ))}
    </div>
  );
}
