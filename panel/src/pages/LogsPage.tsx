import { useCallback, useState, type FormEvent } from "react";
import { fetchLogs, type ApiClient, type LogChannelName, type LogEvent } from "../api/client";
import { useApiData } from "../api/useApiData";
import { ErrorMessage } from "../components/ErrorMessage";
import { MemberSearch } from "../components/MemberSearch";
import { Pager } from "../components/Pager";
import { formatDate } from "../format";
import { dayRange, LOG_CHANNEL_LABELS } from "../moderation";

const PAGE_SIZE = 50;

interface LogFilters {
  channel: LogChannelName | "";
  kind: string;
  subjectId: string;
  actorId: string;
  from: string;
  to: string;
  text: string;
}

const NO_FILTERS: LogFilters = {
  channel: "",
  kind: "",
  subjectId: "",
  actorId: "",
  from: "",
  to: "",
  text: "",
};

export function LogsPage() {
  const [draft, setDraft] = useState(NO_FILTERS);
  const [filters, setFilters] = useState(NO_FILTERS);
  const [page, setPage] = useState(1);
  const load = useCallback(
    (client: ApiClient) =>
      fetchLogs(client, {
        log_channel: filters.channel,
        kind: filters.kind.trim(),
        subject_id: filters.subjectId.trim(),
        actor_id: filters.actorId.trim(),
        text: filters.text.trim(),
        ...dayRange(filters.from, filters.to),
        page,
        page_size: PAGE_SIZE,
      }),
    [filters, page],
  );
  const { result, reload } = useApiData(load);
  const channels =
    result.state === "ready"
      ? result.data.channels
      : (Object.keys(LOG_CHANNEL_LABELS) as LogChannelName[]);

  function apply(event: FormEvent) {
    event.preventDefault();
    setFilters(draft);
    setPage(1);
  }

  const set = (field: keyof LogFilters) => (value: string) =>
    setDraft((current) => ({ ...current, [field]: value }));

  return (
    <section>
      <div className="section-header">
        <h1>Logs</h1>
        <button type="button" className="button" onClick={reload}>
          Refresh
        </button>
      </div>
      <p className="muted">Only events from the log channels you can see on Discord.</p>
      <MemberSearch onPick={(id) => setDraft((current) => ({ ...current, subjectId: id }))} />
      <form className="filters" onSubmit={apply} aria-label="Filters">
        <label>
          Log channel
          <select value={draft.channel} onChange={(e) => set("channel")(e.target.value)}>
            <option value="">All</option>
            {channels.map((channel) => (
              <option key={channel} value={channel}>
                {LOG_CHANNEL_LABELS[channel] ?? channel}
              </option>
            ))}
          </select>
        </label>
        <label>
          Kind
          <input
            value={draft.kind}
            maxLength={40}
            placeholder="e.g. message_delete"
            onChange={(e) => set("kind")(e.target.value)}
          />
        </label>
        <label>
          Person (ID)
          <input
            value={draft.subjectId}
            inputMode="numeric"
            onChange={(e) => set("subjectId")(e.target.value)}
          />
        </label>
        <label>
          Done by (ID)
          <input
            value={draft.actorId}
            inputMode="numeric"
            onChange={(e) => set("actorId")(e.target.value)}
          />
        </label>
        <label>
          From
          <input type="date" value={draft.from} onChange={(e) => set("from")(e.target.value)} />
        </label>
        <label>
          To
          <input type="date" value={draft.to} onChange={(e) => set("to")(e.target.value)} />
        </label>
        <label>
          Text
          <input value={draft.text} maxLength={200} onChange={(e) => set("text")(e.target.value)} />
        </label>
        <div className="filter-buttons">
          <button type="submit" className="button button-primary">
            Apply
          </button>
          <button
            type="button"
            className="button"
            onClick={() => {
              setDraft(NO_FILTERS);
              setFilters(NO_FILTERS);
              setPage(1);
            }}
          >
            Clear
          </button>
        </div>
      </form>
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" && (
        <>
          {result.data.channels.length === 0 && (
            <p className="notice">You cannot see any log channel on Discord.</p>
          )}
          {result.data.items.length === 0 ? (
            <p>No events found.</p>
          ) : (
            <LogTable events={result.data.items} />
          )}
          <Pager page={page} pageSize={PAGE_SIZE} total={result.data.total} onPage={setPage} />
        </>
      )}
    </section>
  );
}

function LogTable({ events }: { events: LogEvent[] }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Date</th>
            <th scope="col">Channel</th>
            <th scope="col">Kind</th>
            <th scope="col">Event</th>
          </tr>
        </thead>
        <tbody>
          {events.map((event) => (
            <tr key={event.id}>
              <td>{formatDate(event.created_at)}</td>
              <td>{LOG_CHANNEL_LABELS[event.log_channel] ?? event.log_channel}</td>
              <td>
                <code>{event.kind}</code>
              </td>
              <td className="log-content">{event.content}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
