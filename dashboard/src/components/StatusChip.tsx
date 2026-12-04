import { PROJECT_LABEL, PROJECT_TONE, STATUS_LABEL, STATUS_TONE } from "../format";
import type { IncidentStatus, ProjectStatus } from "../types";

export function StatusChip({ status }: { status: IncidentStatus }) {
  return <span className={`chip ${STATUS_TONE[status]}`}>{STATUS_LABEL[status]}</span>;
}

export function ProjectChip({ status }: { status: ProjectStatus }) {
  return <span className={`chip ${PROJECT_TONE[status]}`}>{PROJECT_LABEL[status]}</span>;
}
