import { dueLabel, formatNumber, formatPercent, timeAgo, titleCase } from '@/lib/format';

const NOW = Date.parse('2026-12-03T12:00:00Z');

test('timeAgo buckets', () => {
  expect(timeAgo(null)).toBe('—');
  expect(timeAgo('nonsense')).toBe('—');
  expect(timeAgo('2026-12-03T11:59:50Z', NOW)).toBe('just now');
  expect(timeAgo('2026-12-03T11:50:00Z', NOW)).toBe('10 min ago');
  expect(timeAgo('2026-12-03T09:00:00Z', NOW)).toBe('3 h ago');
  expect(timeAgo('2026-11-30T12:00:00Z', NOW)).toBe('3 d ago');
});

test('numbers, percents and labels', () => {
  expect(formatNumber(21.456, 1, '°C')).toBe('21.5 °C');
  expect(formatNumber(null)).toBe('—');
  expect(formatNumber(Number.NaN)).toBe('—');
  expect(formatPercent(0.873)).toBe('87 %');
  expect(titleCase('in_progress')).toBe('In Progress');
  expect(titleCase(undefined)).toBe('—');
});

test('dueLabel says overdue only when past', () => {
  expect(dueLabel(null, NOW)).toBe('no due date');
  expect(dueLabel('2026-12-01T00:00:00Z', NOW)).toMatch(/^overdue since /);
  expect(dueLabel('2026-12-05T00:00:00Z', NOW)).toMatch(/^due /);
});
