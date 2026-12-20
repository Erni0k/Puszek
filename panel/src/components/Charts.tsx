// Small charts drawn as SVG. Labels are text nodes, so Discord data stays text.

export interface Bar {
  label: string;
  value: number;
}

const ROW = 28;
const LABEL_WIDTH = 140;
const BAR_AREA = 360;

/** One horizontal bar per item, longest for the largest value. */
export function BarChart({ title, bars }: { title: string; bars: Bar[] }) {
  if (bars.length === 0) return <p className="muted">No data.</p>;
  const max = Math.max(1, ...bars.map((bar) => bar.value));
  const height = bars.length * ROW;
  return (
    <svg
      className="chart"
      viewBox={`0 0 ${LABEL_WIDTH + BAR_AREA + 50} ${height}`}
      role="img"
      aria-label={title}
    >
      {bars.map((bar, index) => {
        const y = index * ROW;
        const width = (bar.value / max) * BAR_AREA;
        return (
          <g key={bar.label}>
            <text x={LABEL_WIDTH - 8} y={y + ROW / 2} className="chart-label" textAnchor="end">
              {bar.label}
            </text>
            <rect
              x={LABEL_WIDTH}
              y={y + 5}
              width={Math.max(width, 1)}
              height={ROW - 10}
              className="chart-bar chart-series-0"
            >
              <title>{`${bar.label}: ${bar.value}`}</title>
            </rect>
            <text x={LABEL_WIDTH + width + 6} y={y + ROW / 2} className="chart-value">
              {bar.value}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export interface Series {
  label: string;
  values: number[];
}

const PLOT_HEIGHT = 150;
const AXIS = 24;
const GROUP_WIDTH = 60;
const LEFT = 36;

/** Grouped vertical bars: one group per period, one bar per series. */
export function GroupedBarChart({
  title,
  periods,
  series,
}: {
  title: string;
  periods: string[];
  series: Series[];
}) {
  const max = Math.max(1, ...series.flatMap((item) => item.values));
  const barWidth = (GROUP_WIDTH - 12) / Math.max(1, series.length);
  const width = LEFT + periods.length * GROUP_WIDTH;
  return (
    <figure className="chart-figure">
      <svg
        className="chart"
        style={{ minWidth: periods.length * 32 }}
        viewBox={`0 0 ${width} ${PLOT_HEIGHT + AXIS + 8}`}
        role="img"
        aria-label={title}
      >
        <text x={LEFT - 6} y={12} className="chart-value" textAnchor="end">
          {max}
        </text>
        <text x={LEFT - 6} y={PLOT_HEIGHT + 8} className="chart-value" textAnchor="end">
          0
        </text>
        <line
          x1={LEFT}
          x2={width}
          y1={PLOT_HEIGHT + 8}
          y2={PLOT_HEIGHT + 8}
          className="chart-axis"
        />
        {periods.map((period, group) => {
          const x = LEFT + group * GROUP_WIDTH + 6;
          return (
            <g key={group}>
              {series.map((item, index) => {
                const value = item.values[group] ?? 0;
                const height = (value / max) * PLOT_HEIGHT;
                return (
                  <rect
                    key={item.label}
                    x={x + index * barWidth}
                    y={PLOT_HEIGHT + 8 - height}
                    width={barWidth - 2}
                    height={height}
                    className={`chart-bar chart-series-${index}`}
                  >
                    <title>{`${period}, ${item.label}: ${value}`}</title>
                  </rect>
                );
              })}
              <text
                x={x + (GROUP_WIDTH - 12) / 2}
                y={PLOT_HEIGHT + AXIS + 4}
                className="chart-label"
                textAnchor="middle"
              >
                {period}
              </text>
            </g>
          );
        })}
      </svg>
      {series.length > 1 && (
        <figcaption className="chart-legend">
          {series.map((item, index) => (
            <span key={item.label}>
              <span className={`chart-swatch chart-series-${index}`} aria-hidden="true" />
              {item.label}
            </span>
          ))}
        </figcaption>
      )}
    </figure>
  );
}
