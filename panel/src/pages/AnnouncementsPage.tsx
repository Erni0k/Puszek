import { useState, type FormEvent } from "react";
import type {
  AnnouncementCreate,
  AnnouncementList,
  AnnouncementPreview,
  ApiClient,
  ScheduledItem,
} from "../api/client";
import { useApi } from "../api/context";
import { useAction } from "../api/useAction";
import { useApiData } from "../api/useApiData";
import { ErrorMessage } from "../components/ErrorMessage";
import { discordLink } from "./EventsPage";

const loadAnnouncements = (client: ApiClient) => client.announcements();

interface Done {
  text: string;
  link: string | null;
}

export function AnnouncementsPage() {
  const { result, reload } = useApiData(loadAnnouncements);
  // Kept here: the list reloads after a change, which remounts the form.
  const [done, setDone] = useState<Done | null>(null);
  const onSent = (sent: Done) => {
    setDone(sent);
    reload();
  };
  return (
    <section>
      <div className="section-header">
        <h1>Announcements</h1>
        <button type="button" className="button" onClick={reload}>
          Refresh
        </button>
      </div>
      {done !== null && (
        <p className="notice" role="status">
          {done.text}{" "}
          {done.link !== null && (
            <a href={done.link} target="_blank" rel="noreferrer">
              Open on Discord
            </a>
          )}
        </p>
      )}
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" && (
        <AnnouncementsView list={result.data} onChange={reload} onSent={onSent} />
      )}
    </section>
  );
}

interface AnnouncementsViewProps {
  list: AnnouncementList;
  onChange: () => void;
  onSent: (done: Done) => void;
}

function AnnouncementsView({ list, onChange, onSent }: AnnouncementsViewProps) {
  return (
    <>
      <h2>New announcement</h2>
      <AnnouncementForm list={list} onSent={onSent} />
      <h2>Scheduled</h2>
      {list.scheduled.length === 0 ? (
        <p className="muted">Nothing scheduled.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">When ({list.timezone})</th>
              <th scope="col">Channel</th>
              <th scope="col">Announcement</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {list.scheduled.map((item) => (
              <ScheduledRow key={item.id} item={item} list={list} onCancelled={onChange} />
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

interface ScheduledRowProps {
  item: ScheduledItem;
  list: AnnouncementList;
  onCancelled: () => void;
}

function ScheduledRow({ item, list, onCancelled }: ScheduledRowProps) {
  const client = useApi();
  const { busy, error, run } = useAction();
  const channel = list.channels.find((option) => option.id === item.channel_id);
  const cancel = () =>
    run(async () => {
      await client.cancelAnnouncement(item.id);
      onCancelled();
    });
  return (
    <tr>
      <td>{item.send_at_local}</td>
      <td>{channel ? `#${channel.name}` : item.channel_id}</td>
      <td>
        #{item.id} {item.title ?? item.content.slice(0, 60)}
        {error !== null && <ErrorMessage error={error} />}
      </td>
      <td>
        <button type="button" className="button" disabled={busy} onClick={cancel}>
          Cancel
        </button>
      </td>
    </tr>
  );
}

const EMPTY_FORM = { channelId: "", roleId: "", title: "", content: "", sendAt: "" };

function AnnouncementForm(props: { list: AnnouncementList; onSent: (done: Done) => void }) {
  const { list, onSent } = props;
  const client = useApi();
  const { busy, error, run } = useAction();
  const [form, setForm] = useState(EMPTY_FORM);
  const [preview, setPreview] = useState<AnnouncementPreview | null>(null);

  // Any edit makes the preview stale: sending needs a fresh one.
  const set = (change: Partial<typeof EMPTY_FORM>) => {
    setForm((old) => ({ ...old, ...change }));
    setPreview(null);
  };

  const body = (dryRun: boolean): AnnouncementCreate => ({
    channel_id: form.channelId,
    role_id: form.roleId || null,
    title: form.title || null,
    content: form.content,
    send_at: form.sendAt || null,
    dry_run: dryRun,
  });

  const showPreview = (event: FormEvent) => {
    event.preventDefault();
    void run(async () => {
      setPreview((await client.createAnnouncement(body(true))).preview);
    });
  };

  const send = () =>
    run(async () => {
      const answer = await client.createAnnouncement(body(false));
      const text =
        answer.status === "scheduled" && answer.scheduled !== null
          ? `Scheduled as #${answer.scheduled.id} for ${answer.scheduled.send_at_local}.`
          : "Posted.";
      setForm(EMPTY_FORM);
      setPreview(null);
      onSent({ text, link: discordLink(answer.message_url) });
    });

  return (
    <>
      <form className="form" onSubmit={showPreview}>
        {error !== null && <ErrorMessage error={error} />}
        <label className="field">
          Channel
          <select
            required
            value={form.channelId}
            onChange={(e) => set({ channelId: e.target.value })}
          >
            <option value="">Pick a channel</option>
            {list.channels.map((channel) => (
              <option key={channel.id} value={channel.id}>
                #{channel.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          Ping
          <select value={form.roleId} onChange={(e) => set({ roleId: e.target.value })}>
            <option value="">Nobody</option>
            {list.roles.map((role) => (
              <option key={role.id} value={role.id}>
                @{role.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          Title (optional)
          <input
            maxLength={256}
            value={form.title}
            onChange={(e) => set({ title: e.target.value })}
          />
        </label>
        <label className="field">
          Content
          <textarea
            required
            maxLength={4000}
            rows={8}
            value={form.content}
            onChange={(e) => set({ content: e.target.value })}
          />
        </label>
        <label className="field">
          Post at ({list.timezone}, empty: now)
          <input
            type="datetime-local"
            value={form.sendAt}
            onChange={(e) => set({ sendAt: e.target.value })}
          />
        </label>
        <div>
          <button type="submit" className="button" disabled={busy}>
            Preview
          </button>
        </div>
      </form>
      {preview !== null && (
        <PreviewView preview={preview} timezone={list.timezone} busy={busy} onSend={send} />
      )}
    </>
  );
}

interface PreviewProps {
  preview: AnnouncementPreview;
  timezone: string;
  busy: boolean;
  onSend: () => void;
}

/** The message as Discord gets it, shown as plain text (markdown and mentions unrendered). */
function PreviewView({ preview, timezone, busy, onSend }: PreviewProps) {
  return (
    <section className="preview" aria-label="Preview">
      <h2>Preview</h2>
      <p>
        Channel: #{preview.channel_name}.{" "}
        {preview.role_name === null ? "Pings nobody." : `Pings only @${preview.role_name}.`}
      </p>
      {preview.send_at_local !== null && (
        <p>
          Scheduled for {preview.send_at_local} ({timezone}).
        </p>
      )}
      {preview.warning !== null && <p className="notice">{preview.warning}</p>}
      <dl>
        <dt>Message text</dt>
        <dd>
          <pre>{preview.content ?? "(none)"}</pre>
        </dd>
        <dt>Embed title</dt>
        <dd>
          <pre>{preview.embed_title ?? "(none)"}</pre>
        </dd>
        <dt>Embed text</dt>
        <dd>
          <pre>{preview.embed_description ?? ""}</pre>
        </dd>
      </dl>
      <button type="button" className="button button-primary" disabled={busy} onClick={onSend}>
        {preview.send_at_local === null ? "Post now" : "Schedule"}
      </button>
    </section>
  );
}
