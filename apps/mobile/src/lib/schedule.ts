/** Scheduling choices that need no date picker; times are local. */
export function scheduleOptions(now: Date = new Date()): { label: string; at: Date }[] {
  const at = (days: number, hour: number) => {
    const d = new Date(now);
    d.setDate(d.getDate() + days);
    d.setHours(hour, 0, 0, 0);
    return d;
  };
  return [
    { label: 'Tomorrow 09:00', at: at(1, 9) },
    { label: 'In 2 days 09:00', at: at(2, 9) },
    { label: 'In a week 09:00', at: at(7, 9) },
  ];
}
