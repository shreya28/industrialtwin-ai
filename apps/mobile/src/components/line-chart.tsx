import { useMemo, useState } from 'react';
import { type LayoutChangeEvent, StyleSheet, Text, View } from 'react-native';
import Svg, { Line, Path } from 'react-native-svg';

import { Colors, Fonts, Spacing } from '@/constants/theme';
import { formatNumber } from '@/lib/format';

export type Point = { t: number; v: number | null };

type Props = {
  points: Point[];
  label: string;
  unit?: string;
  digits?: number;
  color?: string;
  height?: number;
  /** Optional reference line (for example an alarm limit). */
  threshold?: number | null;
};

/** Build an SVG path; gaps (null values) break the line instead of being interpolated. */
export function buildPath(points: Point[], width: number, height: number, pad = 4): {
  d: string;
  min: number;
  max: number;
} | null {
  const values = points.map((p) => p.v).filter((v): v is number => v !== null && Number.isFinite(v));
  if (values.length < 2 || width <= 0) return null;
  let min = Math.min(...values);
  let max = Math.max(...values);
  if (min === max) {
    min -= 1;
    max += 1;
  }
  const t0 = points[0].t;
  const t1 = points[points.length - 1].t;
  const span = t1 - t0 || 1;
  const x = (t: number) => pad + ((t - t0) / span) * (width - 2 * pad);
  const y = (v: number) => pad + (1 - (v - min) / (max - min)) * (height - 2 * pad);
  let d = '';
  let pen = false;
  for (const p of points) {
    if (p.v === null || !Number.isFinite(p.v)) {
      pen = false;
      continue;
    }
    d += `${pen ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`;
    pen = true;
  }
  return { d, min, max };
}

/** A compact trend line with min/max/latest labels and a screen-reader summary. */
export function LineChart({
  points,
  label,
  unit = '',
  digits = 1,
  color = Colors.accent,
  height = 120,
  threshold = null,
}: Props) {
  const [width, setWidth] = useState(0);
  const path = useMemo(() => buildPath(points, width, height), [points, width, height]);
  const latest = [...points].reverse().find((p) => p.v !== null)?.v ?? null;

  const onLayout = (e: LayoutChangeEvent) => setWidth(e.nativeEvent.layout.width);
  const summary = path
    ? `${label}: latest ${formatNumber(latest, digits, unit)}, range ${formatNumber(path.min, digits)} to ${formatNumber(path.max, digits, unit)}`
    : `${label}: not enough data`;

  return (
    <View style={styles.wrap} accessible accessibilityLabel={summary}>
      <View style={styles.header}>
        <Text style={styles.label}>{label}</Text>
        <Text style={[styles.latest, { color }]}>{formatNumber(latest, digits, unit)}</Text>
      </View>
      <View style={{ height }} onLayout={onLayout}>
        {path ? (
          <Svg width={width} height={height}>
            {threshold !== null && path.max >= threshold && path.min <= threshold ? (
              <Line
                x1={0}
                x2={width}
                y1={4 + (1 - (threshold - path.min) / (path.max - path.min)) * (height - 8)}
                y2={4 + (1 - (threshold - path.min) / (path.max - path.min)) * (height - 8)}
                stroke={Colors.warning}
                strokeDasharray="4 4"
                strokeWidth={1}
              />
            ) : null}
            <Path d={path.d} stroke={color} strokeWidth={2} fill="none" strokeLinejoin="round" />
          </Svg>
        ) : (
          <View style={styles.empty}>
            <Text style={styles.emptyText}>Not enough data for a trend yet</Text>
          </View>
        )}
      </View>
      {path ? (
        <View style={styles.footer}>
          <Text style={styles.axis}>min {formatNumber(path.min, digits)}</Text>
          <Text style={styles.axis}>max {formatNumber(path.max, digits)}</Text>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: Spacing.one },
  header: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline' },
  label: { color: Colors.textSecondary, fontSize: 12 },
  latest: { fontSize: 15, fontWeight: '600', fontFamily: Fonts?.mono },
  footer: { flexDirection: 'row', justifyContent: 'space-between' },
  axis: { color: Colors.textSecondary, fontSize: 10, fontFamily: Fonts?.mono },
  empty: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  emptyText: { color: Colors.textSecondary, fontSize: 12 },
});
