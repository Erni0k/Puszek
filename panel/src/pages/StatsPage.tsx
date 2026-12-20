import { useCallback, useState } from "react";
import {
  fetchStats,
  type ApiClient,
  type CaseAction,
  type Stats,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { BarChart, GroupedBarChart } from "../components/Charts";
import { ErrorMessage } from "../components/ErrorMessage";
import { ACTION_LABELS } from "../moderation";

const PERIODS = [7, 30, 90, 365];

export function StatsPage() {
  const [days, setDays] = useState(30);
  const load = useCallback(
    (client: ApiClient) => fetchStats(client, days),
    [days],
  );
  const { result, reload } = useApiData(load);
  return (
    <section>
      <div className="section-header">
        <h1>Statistics</h1>
        <div className="inline-form">
          <label>
            Period
            <select
              value={days}
              onChange={(event) => setDays(Number(event.target.value))}
            >
              {PERIODS.map((period) => (
                <option key={period} value={period}>
                  Last {period} days
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="button" onClick={reload}>
            Refresh
          </button>
        </div>
      </div>
      {result.state === "loading" && <p role="status">Loading…</p>}
      {result.state === "error" && (
        <ErrorMessage error={result.error} onRetry={reload} />
      )}
      {result.state === "ready" && <StatsView stats={result.data} />}
    </section>
  );
}

const weekLabel = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, {
    day: "numeric",
    month: "numeric",
  });

const sum = (counts: Partial<Record<CaseAction, number>>) =>
  Object.values(counts).reduce((total, value) => total + (value ?? 0), 0);

function StatsView({ stats }: { stats: Stats }) {
  const periods = stats.weeks.map((week) => weekLabel(week.start));
  const memberLog = stats.joins !== null;
  const caseBars = Object.entries(stats.cases).map(([action, value]) => ({
    label: ACTION_LABELS[action as CaseAction] ?? action,
    value: value ?? 0,
  }));
  return (
    <>
      <dl className="stats">
        <Stat label="Cases" value={sum(stats.cases)} />
        {memberLog && (
          <>
            <Stat label="Joins" value={stats.joins} />
            <Stat label="Leaves" value={stats.leaves} />
          </>
        )}
        <Stat label="Rules accepted" value={stats.rules_accepted} />
        <Stat label="Events held" value={stats.events.held} />
        <Stat label="Events cancelled" value={stats.events.cancelled} />
        <Stat label="Sign-ups" value={stats.events.signups} />
        <Stat label="Check-ins" value={stats.events.check_ins} />
      </dl>
      <h2>Cases by type</h2>
      <BarChart title="Cases by type" bars={caseBars} />
      <h2>Cases per week</h2>
      <GroupedBarChart
        title="Cases per week"
        periods={periods}
        series={[
          {
            label: "Cases",
            values: stats.weeks.map((week) => sum(week.cases)),
          },
        ]}
      />
      {memberLog && (
        <>
          <h2>Joins and leaves per week</h2>
          <GroupedBarChart
            title="Joins and leaves per week"
            periods={periods}
            series={[
              {
                label: "Joins",
                values: stats.weeks.map((week) => week.joins ?? 0),
              },
              {
                label: "Leaves",
                values: stats.weeks.map((week) => week.leaves ?? 0),
              },
            ]}
          />
        </>
      )}
      <h2>Rules and events per week</h2>
      <GroupedBarChart
        title="Rules accepted and check-ins per week"
        periods={periods}
        series={[
          {
            label: "Rules accepted",
            values: stats.weeks.map((week) => week.rules_accepted),
          },
          {
            label: "Check-ins",
            values: stats.weeks.map((week) => week.check_ins),
          },
        ]}
      />
      <p className="muted">
        {memberLog
          ? "Joins and leaves come from the stored logs, so they reach back as far as the log retention."
          : "Joins and leaves are hidden because you cannot see the member log on Discord."}
      </p>
    </>
  );
}

function Stat({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="stat">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
