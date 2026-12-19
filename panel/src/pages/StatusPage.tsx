import type { ApiClient, Status } from "../api/client";
import { useApiData } from "../api/useApiData";
import { ErrorMessage } from "../components/ErrorMessage";
import { formatDate, formatDuration } from "../format";

const loadStatus = (client: ApiClient) => client.status();

export function StatusPage() {
  const { result, reload } = useApiData(loadStatus);
  return (
    <section>
      <div className="section-header">
        <h1>Status</h1>
        <button type="button" className="button" onClick={reload}>
          Refresh
        </button>
      </div>
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" && <StatusView status={result.data} />}
    </section>
  );
}

function StatusView({ status }: { status: Status }) {
  return (
    <>
      <dl className="stats">
        <Stat label="Version" value={status.version} />
        <Stat label="Running since" value={formatDate(status.started_at)} />
        <Stat label="Uptime" value={formatDuration(status.uptime_seconds)} />
        <Stat
          label="Latency"
          value={status.latency_ms === null ? "Unknown" : `${status.latency_ms} ms`}
        />
        <Stat
          label="Members"
          value={status.member_count === null ? "Unknown" : String(status.member_count)}
        />
      </dl>
      <h2>Modules</h2>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Module</th>
            <th scope="col">State</th>
          </tr>
        </thead>
        <tbody>
          {status.modules.map((module) => (
            <tr key={module.name}>
              <td>
                {module.name}
                {module.protected && <span className="badge">protected</span>}
              </td>
              <td className={module.enabled ? "state-on" : "state-off"}>
                {module.enabled ? "Enabled" : "Disabled"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="stat">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
