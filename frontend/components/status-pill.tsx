import type { WorkflowStatus } from "@/lib/workbench-types";

const statusLabels: Record<WorkflowStatus, string> = {
  cancelled: "Cancelled",
  pending: "Pending",
  running: "Running",
  success: "Success",
  waiting_review: "Review",
  failed: "Failed",
  revised: "Revised",
};

export function StatusPill({ status }: { status: WorkflowStatus }) {
  return <span className={`status-pill status-${status}`}>{statusLabels[status]}</span>;
}
