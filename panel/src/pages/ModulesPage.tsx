import { useState } from "react";
import { ApiError, type ApiClient, type ModuleStatus } from "../api/client";
import { useApi, useSession } from "../api/context";
import { useApiData } from "../api/useApiData";
import { ErrorMessage } from "../components/ErrorMessage";

const loadModules = async (client: ApiClient) => (await client.modules()).modules;

export function ModulesPage() {
  const { result, reload } = useApiData(loadModules);
  const readOnly = useSession().level !== "admin";
  return (
    <section>
      <div className="section-header">
        <h1>Modules</h1>
        <button type="button" className="button" onClick={reload}>
          Refresh
        </button>
      </div>
      {readOnly && <p className="notice">Only the board can turn modules on and off.</p>}
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" && <ModulesView initial={result.data} readOnly={readOnly} />}
    </section>
  );
}

interface Notice {
  text: string;
  // Set when Discord kept the old command list: sending the same state retries the sync.
  retry: ModuleStatus | null;
}

function ModulesView({ initial, readOnly }: { initial: ModuleStatus[]; readOnly: boolean }) {
  const client = useApi();
  const [modules, setModules] = useState(initial);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  async function update(module: ModuleStatus, enabled: boolean) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const answer = await client.updateModule(module.name, enabled);
      setModules((current) =>
        current.map((item) => (item.name === answer.module.name ? answer.module : item)),
      );
      setNotice({ text: answer.message, retry: answer.synced ? null : answer.module });
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      setError(caught);
    } finally {
      setBusy(false);
      setConfirming(null);
    }
  }

  const retry = notice?.retry ?? null;
  return (
    <>
      {notice && (
        <p
          className={retry ? "notice notice-error" : "notice"}
          role={retry ? "alert" : "status"}
        >
          {notice.text}
          {retry && (
            <>
              {" "}
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void update(retry, retry.enabled)}
              >
                Retry
              </button>
            </>
          )}
        </p>
      )}
      {error && <ErrorMessage error={error} />}
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Module</th>
            <th scope="col">State</th>
          </tr>
        </thead>
        <tbody>
          {modules.map((module) => (
            <tr key={module.name}>
              <td>
                {module.name}
                {module.protected && <span className="badge">always on</span>}
              </td>
              <td>
                {confirming === module.name ? (
                  <span className="confirm">
                    {module.enabled ? "Turn off" : "Turn on"} {module.name}?{" "}
                    <button
                      type="button"
                      className="button button-primary"
                      disabled={busy}
                      onClick={() => void update(module, !module.enabled)}
                    >
                      Confirm
                    </button>{" "}
                    <button
                      type="button"
                      className="button"
                      disabled={busy}
                      onClick={() => setConfirming(null)}
                    >
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    role="switch"
                    aria-checked={module.enabled}
                    aria-label={`Module ${module.name}`}
                    className={`switch ${module.enabled ? "state-on" : "state-off"}`}
                    disabled={readOnly || module.protected || busy}
                    onClick={() => setConfirming(module.name)}
                  >
                    {module.enabled ? "Enabled" : "Disabled"}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
