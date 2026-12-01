export function formatSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(1)} GB`;
}

/** When a calendar event is, short: "Now", "Today 4:00 PM", "Tomorrow 10:30 AM", "Fri 4:00 PM", "Wed 25 Nov, 3:00 PM". */
export function eventWhen(startAt: number, endAt: number, now: Date = new Date()): string {
  const start = new Date(startAt * 1000);
  if (start <= now && now.getTime() < endAt * 1000) return "Now";
  const time = start.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(start) - midnight(now)) / 86_400_000);
  if (days <= 0) return `Today ${time}`;
  if (days === 1) return `Tomorrow ${time}`;
  if (days < 7) return `${start.toLocaleDateString([], { weekday: "short" })} ${time}`;
  return `${start.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })}, ${time}`;
}
