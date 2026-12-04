import { useEffect } from "react";
import { Link } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { StatusChip } from "../components/StatusChip";
import { ago } from "../format";
import { usePoll } from "../usePoll";
import { useProject } from "./ProjectShell";

export function ProjectIncidents() {
  const { project } = useProject();
  const backend = useBackend();
  const incidents = usePoll(() => backend.incidents(project.id), 30_000, [project.id]);
  const { reload } = incidents;
  useEffect(() => backend.watchIncidents(() => void reload()), [backend, reload]);

  return (
    <div className="stack-lg">
      {incidents.error && <Notice kind="error">Could not load incidents: {incidents.error}</Notice>}
      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th>Crash</th>
              <th>Where</th>
              <th>Status</th>
              <th className="num">Events</th>
              <th>Last seen</th>
            </tr>
          </thead>
          <tbody>
            {(incidents.data ?? []).map((i) => (
              <tr key={i.id}>
                <td>
                  <Link to={`/projects/${project.id}/incidents/${i.id}`} className="mono">
                    {i.exception_type}
                  </Link>
                  <div className="muted ellipsis">{i.message}</div>
                </td>
                <td className="mono small">
                  {i.file}
                  {i.function ? ` · ${i.function}` : ""}
                </td>
                <td>
                  <StatusChip status={i.status} />
                </td>
                <td className="num">{i.event_count}</td>
                <td className="muted">{ago(i.last_seen)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {incidents.data?.length === 0 && <p className="muted">No crash so far.</p>}
      </div>
    </div>
  );
}
