import { useLocalSearchParams } from 'expo-router';
import { useMemo, useState } from 'react';
import { FlatList, RefreshControl, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { MachineRow } from '@/components/rows';
import { SitePicker } from '@/components/site-picker';
import { StatusBanner } from '@/components/status-banner';
import { Chip, EmptyView, ErrorView, LoadingView, textStyles } from '@/components/ui';
import { Colors, Radius, Spacing } from '@/constants/theme';
import { titleCase } from '@/lib/format';
import { useLiveEvent } from '@/lib/live';
import { applyReadings, applyState, filterMachines, type LiveReading, type MachineSort, sortMachines } from '@/lib/machines';
import { useSite } from '@/lib/site';
import type { MachineState, MachineSummary, Page } from '@/lib/types';
import { useResource } from '@/lib/use-resource';

const STATES: MachineState[] = ['critical', 'warning', 'degraded', 'offline', 'normal'];
const SORTS: { key: MachineSort; label: string }[] = [
  { key: 'attention', label: 'Needs attention' },
  { key: 'tag', label: 'Tag' },
  { key: 'temperature', label: 'Hottest' },
  { key: 'vibration', label: 'Most vibration' },
];

export default function MachinesScreen() {
  const params = useLocalSearchParams<{ state?: string }>();
  const { siteId } = useSite();
  const [search, setSearch] = useState('');
  const [state, setState] = useState<MachineState | null>(
    STATES.includes(params.state as MachineState) ? (params.state as MachineState) : null,
  );
  const [type, setType] = useState<string | null>(null);
  const [sort, setSort] = useState<MachineSort>('attention');
  const res = useResource<Page<MachineSummary>>('/machines', { query: { site_id: siteId, limit: 100 }, cache: true });

  useLiveEvent('readings', (m) => {
    if (!res.data) return;
    const items = applyReadings(res.data.items, (m.items as LiveReading[]) ?? []);
    if (items !== res.data.items) res.setData({ ...res.data, items });
  });
  useLiveEvent('state', (m) => {
    if (!res.data) return;
    const items = applyState(res.data.items, m as unknown as { id: string; state: MachineState });
    if (items !== res.data.items) res.setData({ ...res.data, items });
  });

  const types = useMemo(() => [...new Set((res.data?.items ?? []).map((m) => m.machine_type))].sort(), [res.data]);
  const shown = useMemo(
    () => sortMachines(filterMachines(res.data?.items ?? [], { search, state, type }), sort),
    [res.data, search, state, type, sort],
  );

  return (
    <FlatList
      style={styles.screen}
      contentContainerStyle={styles.content}
      data={shown}
      keyExtractor={(m) => m.id}
      renderItem={({ item }) => <MachineRow m={item} />}
      refreshControl={<RefreshControl refreshing={res.refreshing} onRefresh={res.reload} tintColor={Colors.accent} />}
      keyboardShouldPersistTaps="handled"
      ListHeaderComponent={
        <View style={styles.header}>
          <SitePicker />
          <TextInput
            value={search}
            onChangeText={setSearch}
            placeholder="Search tag, name or site"
            placeholderTextColor={Colors.textSecondary}
            style={styles.search}
            autoCapitalize="none"
            autoCorrect={false}
            clearButtonMode="while-editing"
            accessibilityLabel="Search machines"
          />
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips}>
            <Chip label="All states" selected={state === null} onPress={() => setState(null)} />
            {STATES.map((s) => (
              <Chip key={s} label={titleCase(s)} selected={state === s} onPress={() => setState(state === s ? null : s)} />
            ))}
          </ScrollView>
          {types.length > 1 ? (
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips}>
              <Chip label="All types" selected={type === null} onPress={() => setType(null)} />
              {types.map((t) => (
                <Chip key={t} label={titleCase(t)} selected={type === t} onPress={() => setType(type === t ? null : t)} />
              ))}
            </ScrollView>
          ) : null}
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips}>
            {SORTS.map((s) => (
              <Chip key={s.key} label={`Sort: ${s.label}`} selected={sort === s.key} onPress={() => setSort(s.key)} />
            ))}
          </ScrollView>
          <StatusBanner stale={res.stale} fetchedAt={res.fetchedAt} live />
          {res.data ? (
            <Text style={textStyles.mono} accessibilityLiveRegion="polite">
              {shown.length === res.data.items.length
                ? `${res.data.total} machines`
                : `${shown.length} of ${res.data.items.length} machines`}
            </Text>
          ) : null}
        </View>
      }
      ListEmptyComponent={
        res.loading ? (
          <LoadingView />
        ) : res.error && !res.data ? (
          <ErrorView message={res.error} onRetry={res.reload} />
        ) : (
          <EmptyView title="No machines match" body="Change the search or filters." />
        )
      }
      ItemSeparatorComponent={() => <View style={{ height: Spacing.two }} />}
    />
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, paddingBottom: Spacing.five },
  header: { gap: Spacing.two, marginBottom: Spacing.two },
  chips: { gap: Spacing.two },
  search: {
    minHeight: 44,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.md,
    paddingHorizontal: Spacing.three,
    color: Colors.text,
    backgroundColor: Colors.surface,
    fontSize: 15,
  },
});
