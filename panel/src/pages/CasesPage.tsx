import { useCallback, useState, type FormEvent } from "react";
import {
  ApiError,
  editCaseReason,
  fetchCase,
  fetchCases,
  type ApiClient,
  type CaseAction,
  type ModCase,
} from "../api/client";
import { useApi } from "../api/context";
import { useApiData } from "../api/useApiData";
import { ErrorMessage } from "../components/ErrorMessage";
import { MemberSearch } from "../components/MemberSearch";
import { Pager } from "../components/Pager";
import { formatDate, formatDuration } from "../format";
import { ACTION_LABELS, CASE_ACTIONS, dayRange, reasonLimit } from "../moderation";

const PAGE_SIZE = 25;

interface CaseFilters {
  userId: string;
  moderatorId: string;
  action: CaseAction | "";
  from: string;
  to: string;
}

const NO_FILTERS: CaseFilters = { userId: "", moderatorId: "", action: "", from: "", to: "" };

export function CasesPage() {
  const [draft, setDraft] = useState(NO_FILTERS);
  const [filters, setFilters] = useState(NO_FILTERS);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<number | null>(null);
  const load = useCallback(
    (client: ApiClient) =>
      fetchCases(client, {
        user_id: filters.userId.trim(),
        moderator_id: filters.moderatorId.trim(),
        action: filters.action,
        ...dayRange(filters.from, filters.to),
        page,
        page_size: PAGE_SIZE,
      }),
    [filters, page],
  );
  const { result, reload } = useApiData(load);

  function apply(event: FormEvent) {
    event.preventDefault();
    setFilters(draft);
    setPage(1);
  }

  const set = (field: keyof CaseFilters) => (value: string) =>
    setDraft((current) => ({ ...current, [field]: value }));

  return (
    <section>
      <div className="section-header">
        <h1>Cases</h1>
        <button type="button" className="button" onClick={reload}>
          Refresh
        </button>
      </div>
      <p className="muted">Punishments are given with commands on Discord.</p>
      <MemberSearch onPick={(id) => setDraft((current) => ({ ...current, userId: id }))} />
      <form className="filters" onSubmit={apply} aria-label="Filters">
        <label>
          Person (ID)
          <input
            value={draft.userId}
            inputMode="numeric"
            onChange={(e) => set("userId")(e.target.value)}
          />
        </label>
        <label>
          Moderator (ID)
          <input
            value={draft.moderatorId}
            inputMode="numeric"
            onChange={(e) => set("moderatorId")(e.target.value)}
          />
        </label>
        <label>
          Type
          <select value={draft.action} onChange={(e) => set("action")(e.target.value)}>
            <option value="">All</option>
            {CASE_ACTIONS.map((action) => (
              <option key={action} value={action}>
                {ACTION_LABELS[action]}
              </option>
            ))}
          </select>
        </label>
        <label>
          From
          <input type="date" value={draft.from} onChange={(e) => set("from")(e.target.value)} />
        </label>
        <label>
          To
          <input type="date" value={draft.to} onChange={(e) => set("to")(e.target.value)} />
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
          {result.data.items.length === 0 ? (
            <p>No cases found.</p>
          ) : (
            <CaseTable cases={result.data.items} onOpen={setSelected} />
          )}
          <Pager page={page} pageSize={PAGE_SIZE} total={result.data.total} onPage={setPage} />
        </>
      )}
      {selected !== null && (
        <CaseDetails
          key={selected}
          id={selected}
          onClose={() => setSelected(null)}
          onSaved={reload}
        />
      )}
    </section>
  );
}

function CaseTable({ cases, onOpen }: { cases: ModCase[]; onOpen: (id: number) => void }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Case</th>
            <th scope="col">Type</th>
            <th scope="col">Person</th>
            <th scope="col">Moderator</th>
            <th scope="col">Reason</th>
            <th scope="col">Date</th>
          </tr>
        </thead>
        <tbody>
          {cases.map((item) => (
            <tr key={item.id}>
              <td>
                <button type="button" className="link-button" onClick={() => onOpen(item.id)}>
                  #{item.id}
                </button>
              </td>
              <td>{ACTION_LABELS[item.action] ?? item.action}</td>
              <td>
                {item.user_name}
                <div className="muted small">{item.user_id}</div>
              </td>
              <td>{item.moderator_name ?? item.moderator_id}</td>
              <td className="clip">{item.reason}</td>
              <td>{formatDate(item.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CaseDetails({
  id,
  onClose,
  onSaved,
}: {
  id: number;
  onClose: () => void;
  onSaved: () => void;
}) {
  const load = useCallback((client: ApiClient) => fetchCase(client, id), [id]);
  const { result, reload } = useApiData(load);
  return (
    <section className="details" aria-label={`Case #${id}`}>
      <div className="section-header">
        <h2>Case #{id}</h2>
        <button type="button" className="button" onClick={onClose}>
          Close
        </button>
      </div>
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" && (
        <CaseView
          item={result.data}
          onSaved={() => {
            reload();
            onSaved();
          }}
        />
      )}
    </section>
  );
}

function CaseView({ item, onSaved }: { item: ModCase; onSaved: () => void }) {
  return (
    <>
      <dl className="facts">
        <dt>Type</dt>
        <dd>{ACTION_LABELS[item.action] ?? item.action}</dd>
        <dt>Person</dt>
        <dd>
          {item.user_name} ({item.user_id})
        </dd>
        <dt>Moderator</dt>
        <dd>
          {item.moderator_name ?? "Unknown"} ({item.moderator_id})
          {item.automatic && <span className="badge">automatic</span>}
        </dd>
        <dt>Date</dt>
        <dd>{formatDate(item.created_at)}</dd>
        {item.duration_seconds !== null && (
          <>
            <dt>Duration</dt>
            <dd>{formatDuration(item.duration_seconds)}</dd>
          </>
        )}
        {item.dm_sent !== null && (
          <>
            <dt>Message sent</dt>
            <dd>{item.dm_sent ? "Yes" : "No"}</dd>
          </>
        )}
        {item.edited_at !== null && (
          <>
            <dt>Edited</dt>
            <dd>
              {formatDate(item.edited_at)} by {item.edited_by}
            </dd>
          </>
        )}
      </dl>
      <ReasonForm item={item} onSaved={onSaved} />
    </>
  );
}

function ReasonForm({ item, onSaved }: { item: ModCase; onSaved: () => void }) {
  const client = useApi();
  const [reason, setReason] = useState(item.reason);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const label = item.action === "note" ? "Note" : "Reason";

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await editCaseReason(client, item.id, reason.trim());
      onSaved();
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      setError(caught);
    } finally {
      setSaving(false);
    }
  }

  const unchanged = reason.trim() === item.reason || reason.trim() === "";
  return (
    <form className="reason-form" onSubmit={save}>
      <label>
        {label}
        <textarea
          value={reason}
          rows={4}
          maxLength={reasonLimit(item.action)}
          onChange={(event) => setReason(event.target.value)}
        />
      </label>
      {error && <ErrorMessage error={error} />}
      <button type="submit" className="button button-primary" disabled={saving || unchanged}>
        {saving ? "Saving…" : `Save ${label.toLowerCase()}`}
      </button>
    </form>
  );
}
