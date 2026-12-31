/**
 * dd/mm/yyyy date display — the markbook format everywhere (owner decision,
 * 2026-12-22). Kept as pure functions so every screen formats identically and
 * the rule can be locked/verified.
 *
 * Date-only strings ("2026-01-05") are parsed as LOCAL calendar dates, not UTC
 * instants: `new Date("2026-01-05")` lands on UTC midnight and renders the
 * previous day in timezones behind UTC. Strings with a time component are real
 * instants and go through the normal parser.
 */

function toDate(value: string | Date): Date | null {
  if (value instanceof Date)
    return Number.isNaN(value.getTime()) ? null : value;
  const s = value.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    const [y, m, d] = s.split("-").map(Number);
    if (!y || !m || !d) return null;
    const date = new Date(y, m - 1, d);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

const two = (n: number): string => String(n).padStart(2, "0");

/** "05/01/2026" — dd/mm/yyyy; "" for missing or unparseable input. */
export function fmtDate(value: string | Date | null | undefined): string {
  if (value == null || value === "") return "";
  const d = toDate(value);
  if (!d) return "";
  return `${two(d.getDate())}/${two(d.getMonth() + 1)}/${d.getFullYear()}`;
}

/** "05/01/2026 14:30" — dd/mm/yyyy hh:mm (24h); "" for missing input. */
export function fmtDateTime(value: string | Date | null | undefined): string {
  if (value == null || value === "") return "";
  const d = toDate(value);
  if (!d) return "";
  return `${fmtDate(d)} ${two(d.getHours())}:${two(d.getMinutes())}`;
}
