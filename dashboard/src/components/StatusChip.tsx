import { STATUS_LABEL, STATUS_TONE } from "../format";
import type { IncidentStatus } from "../types";

export function StatusChip({ status }: { status: IncidentStatus }) {
  return <span className={`chip ${STATUS_TONE[status]}`}>{STATUS_LABEL[status]}</span>;
}
