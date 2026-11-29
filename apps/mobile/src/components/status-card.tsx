import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import { Colors, Fonts, Radius, Spacing } from '@/constants/theme';
import { API_BASE_URL, fetchHealth, type HealthResponse } from '@/lib/api';

type State =
  | { kind: 'loading' }
  | { kind: 'ok'; data: HealthResponse }
  | { kind: 'error'; message: string };

function Dot({ color }: { color: string }) {
  return <View style={[styles.dot, { backgroundColor: color }]} />;
}

/** Live platform health from GET /api/v1/health — no simulated values. */
export function StatusCard() {
  const [state, setState] = useState<State>({ kind: 'loading' });
  const [requestId, setRequestId] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal).then(
      (data) => setState({ kind: 'ok', data }),
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setState({ kind: 'error', message: err instanceof Error ? err.message : 'Unknown error' });
      },
    );
    return () => controller.abort();
  }, [requestId]);

  const refresh = useCallback(() => {
    setState({ kind: 'loading' });
    setRequestId((n) => n + 1);
  }, []);

  const overall =
    state.kind === 'ok'
      ? state.data.status === 'ok'
        ? { label: 'Operational', color: Colors.success }
        : { label: 'Degraded', color: Colors.warning }
      : state.kind === 'error'
        ? { label: 'Offline', color: Colors.danger }
        : { label: 'Checking', color: Colors.textSecondary };

  return (
    <View style={styles.card}>
      <View style={styles.headerRow}>
        <View style={{ flex: 1 }}>
          <Text style={styles.title}>Platform status</Text>
          <Text style={styles.mono} numberOfLines={1}>
            {API_BASE_URL}
          </Text>
        </View>
        <Pressable
          onPress={refresh}
          disabled={state.kind === 'loading'}
          accessibilityRole="button"
          accessibilityLabel="Refresh status"
          style={({ pressed }) => [styles.refresh, pressed && { opacity: 0.6 }]}>
          {state.kind === 'loading' ? (
            <ActivityIndicator size="small" color={Colors.accent} />
          ) : (
            <Text style={styles.refreshText}>Refresh</Text>
          )}
        </Pressable>
      </View>

      <View style={styles.overallRow}>
        <Dot color={overall.color} />
        <Text style={styles.overallText}>{overall.label}</Text>
      </View>

      <View style={styles.list}>
        <View style={styles.row}>
          <Dot color={state.kind === 'ok' ? Colors.success : state.kind === 'error' ? Colors.danger : Colors.textSecondary} />
          <Text style={styles.rowLabel}>API service</Text>
          <Text style={styles.mono}>
            {state.kind === 'error' ? state.message : state.kind === 'ok' ? 'reachable' : '…'}
          </Text>
        </View>
        {state.kind === 'ok' &&
          state.data.dependencies.map((dep) => (
            <View key={dep.name} style={[styles.row, styles.rowDivider]}>
              <Dot color={dep.status === 'ok' ? Colors.success : Colors.danger} />
              <Text style={[styles.rowLabel, { textTransform: 'capitalize' }]}>{dep.name}</Text>
              <Text style={styles.mono}>
                {dep.status === 'ok' ? `${dep.latency_ms?.toFixed(1)} ms` : (dep.detail ?? 'unavailable')}
              </Text>
            </View>
          ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: Colors.surface,
    borderColor: Colors.border,
    borderWidth: 1,
    borderRadius: Radius.lg,
    padding: Spacing.three,
    gap: Spacing.three,
  },
  headerRow: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two },
  title: { color: Colors.text, fontSize: 16, fontWeight: '600', fontFamily: Fonts?.sans },
  mono: { color: Colors.textSecondary, fontSize: 12, fontFamily: Fonts?.mono },
  refresh: {
    minWidth: 72,
    alignItems: 'center',
    paddingVertical: 6,
    paddingHorizontal: 10,
    borderRadius: Radius.sm,
    borderWidth: 1,
    borderColor: Colors.border,
  },
  refreshText: { color: Colors.accent, fontSize: 13, fontWeight: '500' },
  overallRow: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two },
  overallText: { color: Colors.text, fontSize: 14, fontWeight: '500' },
  list: { borderWidth: 1, borderColor: Colors.border, borderRadius: Radius.md },
  row: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two, padding: 12 },
  rowDivider: { borderTopWidth: 1, borderTopColor: Colors.border },
  rowLabel: { flex: 1, color: Colors.text, fontSize: 14 },
  dot: { width: 8, height: 8, borderRadius: 4 },
});
