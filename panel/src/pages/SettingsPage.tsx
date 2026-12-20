import { useId, useState, type FormEvent } from "react";
import {
  ApiError,
  type ApiClient,
  type GuildChannel,
  type GuildRole,
  type Setting,
  type SettingValue,
} from "../api/client";
import { useApi, useSession } from "../api/context";
import { useApiData } from "../api/useApiData";
import { ErrorMessage } from "../components/ErrorMessage";

interface SettingsData {
  settings: Setting[];
  channels: GuildChannel[];
  roles: GuildRole[];
}

const loadSettings = async (client: ApiClient): Promise<SettingsData> => {
  const [settings, channels, roles] = await Promise.all([
    client.settings(),
    client.guildChannels(),
    client.guildRoles(),
  ]);
  return { settings: settings.settings, channels: channels.channels, roles: roles.roles };
};

const TEXT_PREVIEW = 80;

export function SettingsPage() {
  const { result, reload } = useApiData(loadSettings);
  const readOnly = useSession().level !== "admin";
  return (
    <section>
      <div className="section-header">
        <h1>Settings</h1>
        <button type="button" className="button" onClick={reload}>
          Refresh
        </button>
      </div>
      {readOnly && <p className="notice">Only the board can change settings.</p>}
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && <ErrorMessage error={result.error} onRetry={reload} />}
      {result.state === "ready" && (
        <SettingsView data={result.data} readOnly={readOnly} onReload={reload} />
      )}
    </section>
  );
}

interface ViewProps {
  data: SettingsData;
  readOnly: boolean;
  onReload: () => void;
}

function SettingsView({ data, readOnly, onReload }: ViewProps) {
  const sections = new Map<string, Setting[]>();
  for (const setting of data.settings) {
    sections.set(setting.section, [...(sections.get(setting.section) ?? []), setting]);
  }
  return (
    <>
      {[...sections].map(([section, settings]) => (
        <section key={section} className="setting-section">
          <h2>{sectionLabel(section)}</h2>
          {settings.map((setting) => (
            <SettingForm
              key={setting.key}
              initial={setting}
              data={data}
              readOnly={readOnly}
              onReload={onReload}
            />
          ))}
        </section>
      ))}
    </>
  );
}

function sectionLabel(section: string): string {
  return section.charAt(0).toUpperCase() + section.slice(1);
}

/** Form fields hold text; an empty channel or role field means "not set". */
function toDraft(value: SettingValue): string {
  return value === null ? "" : String(value);
}

function fromDraft(setting: Setting, draft: string): SettingValue {
  if (setting.type === "text") return draft;
  if (draft.trim() === "") return null;
  if (setting.type === "int") {
    const number = Number(draft);
    // Anything else goes as typed, and the bot explains what is wrong with it.
    return Number.isInteger(number) ? number : draft;
  }
  return draft;
}

function describeValue(setting: Setting, value: SettingValue, data: SettingsData): string {
  if (value === null) return "Not set";
  if (setting.type === "channel") {
    const channel = data.channels.find((item) => item.id === value);
    return channel ? `#${channel.name}` : `Unknown channel (${value})`;
  }
  if (setting.type === "role") {
    const role = data.roles.find((item) => item.id === value);
    return role ? `@${role.name}` : `Unknown role (${value})`;
  }
  const text = String(value);
  return text.length > TEXT_PREVIEW ? `${text.slice(0, TEXT_PREVIEW)}…` : text;
}

interface FormProps {
  initial: Setting;
  data: SettingsData;
  readOnly: boolean;
  onReload: () => void;
}

function SettingForm({ initial, data, readOnly, onReload }: FormProps) {
  const client = useApi();
  const fieldId = useId();
  const [setting, setSetting] = useState(initial);
  const [draft, setDraft] = useState(toDraft(initial.value));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState(false);

  async function run(change: () => Promise<Setting>) {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const updated = await change();
      setSetting(updated);
      setDraft(toDraft(updated.value));
      setSaved(true);
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    void run(() => client.updateSetting(setting.key, fromDraft(setting, draft), setting.value));
  }

  const dirty = draft !== toDraft(setting.value);
  return (
    <form className="setting" onSubmit={save} aria-label={setting.key}>
      <label htmlFor={fieldId}>
        <code>{setting.key}</code>
        {setting.changed && <span className="badge">changed</span>}
      </label>
      {setting.description && <p className="muted">{setting.description}</p>}
      <SettingField
        id={fieldId}
        setting={setting}
        data={data}
        draft={draft}
        disabled={readOnly || busy}
        onChange={(value) => {
          setDraft(value);
          setSaved(false);
        }}
      />
      <p className="muted">Default: {describeValue(setting, setting.default, data)}</p>
      {!readOnly && (
        <div className="setting-actions">
          <button type="submit" className="button button-primary" disabled={busy || !dirty}>
            Save
          </button>
          {setting.changed && (
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void run(() => client.resetSetting(setting.key, setting.value))}
            >
              Reset to default
            </button>
          )}
          {saved && <span role="status">Saved.</span>}
        </div>
      )}
      {/* After a conflict, load the current values before trying again. */}
      {error &&
        (error.status === 409 ? (
          <ErrorMessage error={error} onRetry={onReload} />
        ) : (
          <ErrorMessage error={error} />
        ))}
    </form>
  );
}

interface FieldProps {
  id: string;
  setting: Setting;
  data: SettingsData;
  draft: string;
  disabled: boolean;
  onChange: (value: string) => void;
}

function SettingField({ id, setting, data, draft, disabled, onChange }: FieldProps) {
  if (setting.type === "int") {
    return (
      <input
        id={id}
        type="number"
        className="field"
        min={setting.minimum}
        max={setting.maximum}
        step={1}
        required={!setting.nullable}
        value={draft}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  }
  if (setting.type === "text") {
    return (
      <textarea
        id={id}
        className="field"
        rows={3}
        maxLength={setting.max_length}
        required={!setting.nullable}
        value={draft}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  }
  const options =
    setting.type === "channel"
      ? data.channels.map((channel) => ({
          id: channel.id,
          label: `${channel.category ? `${channel.category} / ` : ""}#${channel.name}`,
          problem: channel.bot_can_post ? null : "the bot cannot post there",
        }))
      : data.roles.map((role) => ({ id: role.id, label: `@${role.name}`, problem: role.problem }));
  const known = draft === "" || options.some((option) => option.id === draft);
  return (
    <select
      id={id}
      className="field"
      value={draft}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
    >
      {setting.nullable && <option value="">Not set</option>}
      {!known && <option value={draft}>{describeValue(setting, draft, data)}</option>}
      {options.map((option) => (
        <option
          key={option.id}
          value={option.id}
          // A choice the bot would refuse stays visible, with the reason.
          disabled={option.problem !== null && option.id !== setting.value}
          title={option.problem ?? undefined}
        >
          {option.problem === null ? option.label : `${option.label} (${option.problem})`}
        </option>
      ))}
    </select>
  );
}
