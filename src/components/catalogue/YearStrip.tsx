import type { CSSProperties } from "react";

type Props = {
  years: readonly number[];
  counts: ReadonlyMap<number, number> | undefined;
  /** Editions in the archive per year; a year without any is drawn hatched. */
  archived: ReadonlyMap<number, number>;
  /** Accessible summary; without it the strip is decorative (aria-hidden). */
  label?: string;
  /** Tooltip text per cell. */
  cellTitle?: (year: number, count: number, inArchive: boolean) => string;
  className?: string;
};

/** Ramp step for a year's instalments (a monthly series has at most about 12 a year). */
export function stripLevel(count: number): 0 | 1 | 2 | 3 | 4 {
  if (count <= 0) return 0;
  if (count <= 2) return 1;
  if (count <= 5) return 2;
  if (count <= 9) return 3;
  return 4;
}

/**
 * One square per year, darker with more instalments (one hue, light to dark;
 * the dark theme flips the anchor). A year with no editions in the archive is
 * hatched, so a gap there is not mistaken for a pause. Plain HTML and CSS.
 */
export function YearStrip({ years, counts, archived, label, cellTitle, className = "" }: Props) {
  return (
    <div
      className={`year-strip ${className}`.trim()}
      style={{ "--strip-years": years.length } as CSSProperties}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      {years.map((year) => {
        const count = counts?.get(year) ?? 0;
        const inArchive = (archived.get(year) ?? 0) > 0;
        const level = count === 0 && !inArchive ? "na" : stripLevel(count);
        return (
          <span
            key={year}
            className={`ys-cell ys-${level}`}
            data-year={year}
            data-count={count}
            data-archived={inArchive ? "1" : "0"}
            title={cellTitle?.(year, count, inArchive)}
          />
        );
      })}
    </div>
  );
}

/** The ramp's key: fewer … more, and the hatch for years not in the archive. */
export function StripLegend({ less, more, notArchived }: { less: string; more: string; notArchived: string }) {
  return (
    <div className="strip-legend" aria-hidden="true">
      <span>{less}</span>
      {[1, 2, 3, 4].map((level) => (
        <span key={level} className={`ys-cell ys-${level}`} />
      ))}
      <span>{more}</span>
      <span className="ys-cell ys-0" />
      <span>0</span>
      <span className="ys-cell ys-na" />
      <span>{notArchived}</span>
    </div>
  );
}
