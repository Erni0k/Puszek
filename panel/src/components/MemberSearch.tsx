import { useState, type FormEvent } from "react";
import { ApiError, searchMembers, type MemberMatch } from "../api/client";
import { useApi } from "../api/context";
import { ErrorMessage } from "./ErrorMessage";

/** Finds members by name or ID among the members the bot knows; `onPick` gets the ID. */
export function MemberSearch({ onPick }: { onPick: (id: string) => void }) {
  const client = useApi();
  const [text, setText] = useState("");
  const [found, setFound] = useState<MemberMatch[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  async function search(event: FormEvent) {
    event.preventDefault();
    if (!text.trim()) return;
    setError(null);
    try {
      setFound((await searchMembers(client, text.trim())).members);
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      setError(caught);
    }
  }

  return (
    <div className="member-search">
      <form className="inline-form" onSubmit={search} role="search">
        <label>
          Find a member
          <input
            value={text}
            maxLength={100}
            placeholder="Name or ID"
            onChange={(event) => setText(event.target.value)}
          />
        </label>
        <button type="submit" className="button">
          Find
        </button>
      </form>
      {error && <ErrorMessage error={error} />}
      {found !== null && found.length === 0 && <p className="muted">No member found.</p>}
      {found !== null && found.length > 0 && (
        <ul className="member-results">
          {found.map((member) => (
            <li key={member.id}>
              <button
                type="button"
                className="button"
                onClick={() => {
                  onPick(member.id);
                  setFound(null);
                }}
              >
                {member.display_name} ({member.name}) · {member.id}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
