import { useCallback, useState, type FormEvent } from "react";
import {
  attendanceCsvUrl,
  type ApiClient,
  type ChannelOption,
  type EventItem,
  type EventList,
} from "../api/client";
import { useApi, useSession } from "../api/context";
import { useAction } from "../api/useAction";
import { useApiData } from "../api/useApiData";
import { ErrorMessage } from "../components/ErrorMessage";
import { hasLevel } from "../levels";

const loadEvents = (client: ApiClient) => client.events();

export function EventsPage() {
  const { result, reload } = useApiData(loadEvents);
  // Kept here: the list reloads after a change, which remounts the form.
  const [created, setCreated] = useState<EventItem | null>(null);
  const onCreated = (event: EventItem) => {
    setCreated(event);
    reload();
  };
  return (
    <section>
      <div className="section-header">
        <h1>Events</h1>
        <button type="button" className="button" onClick={reload}>
          Refresh
        </button>
      </div>
      {created !== null && (
        <p className="notice" role="status">
          Event #{created.id} created for {created.start_local}.
        </p>
      )}
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" && (
        <EventsView list={result.data} onChange={reload} onCreated={onCreated} />
      )}
    </section>
  );
}

/** Links to Discord only; anything else is not shown as a link. */
export function discordLink(url: string | null): string | null {
  return url !== null && url.startsWith("https://discord.com/") ? url : null;
}

function channelName(channels: ChannelOption[], id: string | null): string | null {
  if (id === null) return null;
  return channels.find((channel) => channel.id === id)?.name ?? id;
}

interface EventsViewProps {
  list: EventList;
  onChange: () => void;
  onCreated: (event: EventItem) => void;
}

function EventsView({ list, onChange, onCreated }: EventsViewProps) {
  const me = useSession();
  const [attendanceOf, setAttendanceOf] = useState<EventItem | null>(null);
  const canExport = hasLevel(me.level, "admin");
  return (
    <>
      <h2>Upcoming</h2>
      {list.events.length === 0 ? (
        <p className="muted">No upcoming events.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Event</th>
              <th scope="col">When ({list.timezone})</th>
              <th scope="col">Where</th>
              <th scope="col">Signed up</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {list.events.map((event) => (
              <EventRow
                key={event.id}
                event={event}
                where={
                  event.location ??
                  channelName(list.voice_channels, event.voice_channel_id) ??
                  "-"
                }
                canExport={canExport}
                onAttendance={() => setAttendanceOf(event)}
                onCancelled={onChange}
              />
            ))}
          </tbody>
        </table>
      )}
      {attendanceOf !== null && (
        <AttendanceView key={attendanceOf.id} event={attendanceOf} timezone={list.timezone} />
      )}
      <h2>New event</h2>
      <EventForm list={list} onCreated={onCreated} />
    </>
  );
}

interface EventRowProps {
  event: EventItem;
  where: string;
  canExport: boolean;
  onAttendance: () => void;
  onCancelled: () => void;
}

function EventRow({ event, where, canExport, onAttendance, onCancelled }: EventRowProps) {
  const client = useApi();
  const { busy, error, run } = useAction();
  const [confirming, setConfirming] = useState(false);
  const link = discordLink(event.message_url);
  const cancel = () =>
    run(async () => {
      await client.cancelEvent(event.id);
      onCancelled();
    });
  return (
    <tr>
      <td>
        #{event.id} {event.title}
        {event.weekly && <span className="badge">weekly</span>}
        {event.status === "active" && <span className="badge">running</span>}
        {link !== null && (
          <>
            {" "}
            <a href={link} target="_blank" rel="noreferrer">
              Message
            </a>
          </>
        )}
        {error !== null && <ErrorMessage error={error} />}
      </td>
      <td>
        {event.start_local} – {event.end_local}
      </td>
      <td>{where}</td>
      <td>{event.signups}</td>
      <td className="actions">
        {canExport && (
          <button type="button" className="button" onClick={onAttendance}>
            Attendance
          </button>
        )}
        {confirming ? (
          <>
            <button type="button" className="button" disabled={busy} onClick={cancel}>
              Confirm cancel
            </button>
            <button type="button" className="button" onClick={() => setConfirming(false)}>
              Keep
            </button>
          </>
        ) : (
          <button type="button" className="button" onClick={() => setConfirming(true)}>
            Cancel event
          </button>
        )}
      </td>
    </tr>
  );
}

function AttendanceView({ event, timezone }: { event: EventItem; timezone: string }) {
  const load = useCallback((client: ApiClient) => client.attendance(event.id), [event.id]);
  const { result, reload } = useApiData(load);
  return (
    <>
      <div className="section-header">
        <h2>Attendance: {event.title}</h2>
        <a className="button" href={attendanceCsvUrl(event.id)} download>
          Download CSV
        </a>
      </div>
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" &&
        (result.data.rows.length === 0 ? (
          <p className="muted">Nobody has signed up or checked in.</p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Signed up</th>
                <th scope="col">Checked in ({timezone})</th>
              </tr>
            </thead>
            <tbody>
              {result.data.rows.map((row) => (
                <tr key={row.user_id}>
                  <td>{row.name}</td>
                  <td>{row.signed_up ? "Yes" : "No"}</td>
                  <td>{row.checked_in_at ?? "No"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
    </>
  );
}

const EMPTY_FORM = {
  title: "",
  description: "",
  start: "",
  end: "",
  place: "location" as "location" | "voice",
  location: "",
  voiceChannelId: "",
  channelId: "",
  weekly: false,
};

function EventForm(props: { list: EventList; onCreated: (event: EventItem) => void }) {
  const { list, onCreated } = props;
  const client = useApi();
  const { busy, error, run } = useAction();
  const [form, setForm] = useState(EMPTY_FORM);
  const set = (change: Partial<typeof EMPTY_FORM>) => setForm((old) => ({ ...old, ...change }));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void run(async () => {
      const answer = await client.createEvent({
        title: form.title,
        description: form.description,
        start: form.start,
        end: form.end,
        location: form.place === "location" ? form.location : null,
        voice_channel_id: form.place === "voice" ? form.voiceChannelId || null : null,
        channel_id: form.channelId || null,
        weekly: form.weekly,
      });
      setForm(EMPTY_FORM);
      onCreated(answer);
    });
  };

  return (
    <form className="form" onSubmit={submit}>
      {error !== null && <ErrorMessage error={error} />}
      <label className="field">
        Title
        <input
          required
          maxLength={100}
          value={form.title}
          onChange={(e) => set({ title: e.target.value })}
        />
      </label>
      <label className="field">
        Description
        <textarea
          required
          maxLength={1000}
          rows={4}
          value={form.description}
          onChange={(e) => set({ description: e.target.value })}
        />
      </label>
      <label className="field">
        Start ({list.timezone})
        <input
          type="datetime-local"
          required
          value={form.start}
          onChange={(e) => set({ start: e.target.value })}
        />
      </label>
      <label className="field">
        End ({list.timezone})
        <input
          type="datetime-local"
          required
          value={form.end}
          onChange={(e) => set({ end: e.target.value })}
        />
      </label>
      <fieldset className="field">
        <legend>Where</legend>
        <label>
          <input
            type="radio"
            name="place"
            checked={form.place === "location"}
            onChange={() => set({ place: "location" })}
          />{" "}
          Place
        </label>{" "}
        <label>
          <input
            type="radio"
            name="place"
            checked={form.place === "voice"}
            onChange={() => set({ place: "voice" })}
          />{" "}
          Voice channel
        </label>
        {form.place === "location" ? (
          <label className="field">
            Place
            <input
              required
              maxLength={100}
              value={form.location}
              onChange={(e) => set({ location: e.target.value })}
            />
          </label>
        ) : (
          <label className="field">
            Voice channel
            <select
              required
              value={form.voiceChannelId}
              onChange={(e) => set({ voiceChannelId: e.target.value })}
            >
              <option value="">Pick a channel</option>
              {list.voice_channels.map((channel) => (
                <option key={channel.id} value={channel.id}>
                  {channel.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </fieldset>
      <label className="field">
        Announcement channel
        <select value={form.channelId} onChange={(e) => set({ channelId: e.target.value })}>
          <option value="">Default (channels.events)</option>
          {list.channels.map((channel) => (
            <option key={channel.id} value={channel.id}>
              #{channel.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        <input
          type="checkbox"
          checked={form.weekly}
          onChange={(e) => set({ weekly: e.target.checked })}
        />{" "}
        Repeat every week
      </label>
      <div>
        <button type="submit" className="button button-primary" disabled={busy}>
          Create event
        </button>
      </div>
    </form>
  );
}
