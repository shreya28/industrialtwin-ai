import { buildPath } from '@/components/line-chart';
import { scheduleOptions } from '@/lib/schedule';

test('buildPath scales points and breaks the line at gaps', () => {
  const out = buildPath(
    [
      { t: 0, v: 0 },
      { t: 1, v: 10 },
      { t: 2, v: null },
      { t: 3, v: 5 },
    ],
    100,
    50,
  );
  expect(out).not.toBeNull();
  const d = JSON.stringify(out);
  expect((d.match(/M/g) ?? []).length).toBe(2);
});

test('schedule choices are in the future at 09:00 local time', () => {
  const now = new Date(2026, 11, 3, 15, 0);
  const opts = scheduleOptions(now);
  expect(opts.map((o) => o.label)).toEqual(['Tomorrow 09:00', 'In 2 days 09:00', 'In a week 09:00']);
  expect(opts[0].at.getDate()).toBe(4);
  expect(opts[0].at.getHours()).toBe(9);
  expect(opts.every((o) => o.at > now)).toBe(true);
});
