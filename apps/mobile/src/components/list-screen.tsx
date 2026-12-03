/** Shared layout for the filterable lists (alerts, incidents, work orders). */
import type { ReactElement, ReactNode } from 'react';
import { FlatList, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { StatusBanner } from '@/components/status-banner';
import { Button, EmptyView, ErrorView, LoadingView, textStyles } from '@/components/ui';
import { Colors, Spacing } from '@/constants/theme';
import type { Page } from '@/lib/types';
import type { Resource } from '@/lib/use-resource';

type Props<T> = {
  res: Resource<Page<T>>;
  renderItem: (item: T) => ReactElement;
  keyOf: (item: T) => string;
  header: ReactNode;
  emptyTitle: string;
  emptyBody?: string;
  noun: string;
  /** Load the next page (when the server has more). */
  onLoadMore?: () => void;
  loadingMore?: boolean;
};

export function ListScreen<T>({ res, renderItem, keyOf, header, emptyTitle, emptyBody, noun, onLoadMore, loadingMore }: Props<T>) {
  const items = res.data?.items ?? [];
  const more = res.data ? res.data.total > items.length : false;
  return (
    <FlatList
      style={styles.screen}
      contentContainerStyle={styles.content}
      data={items}
      keyExtractor={keyOf}
      renderItem={({ item }) => renderItem(item)}
      refreshControl={<RefreshControl refreshing={res.refreshing} onRefresh={res.reload} tintColor={Colors.accent} />}
      ListHeaderComponent={
        <View style={styles.header}>
          {header}
          <StatusBanner stale={res.stale} fetchedAt={res.fetchedAt} />
          {res.error && res.data ? (
            <Text style={styles.error} accessibilityLiveRegion="assertive">
              {res.error}
            </Text>
          ) : null}
          {res.data ? (
            <Text style={textStyles.mono} accessibilityLiveRegion="polite">
              {res.data.total === items.length ? `${res.data.total} ${noun}` : `${items.length} of ${res.data.total} ${noun}`}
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
          <EmptyView title={emptyTitle} body={emptyBody} />
        )
      }
      ListFooterComponent={
        more && onLoadMore ? (
          <View style={{ marginTop: Spacing.three }}>
            <Button label="Load more" variant="secondary" onPress={onLoadMore} busy={loadingMore} />
          </View>
        ) : undefined
      }
      ItemSeparatorComponent={() => <View style={{ height: Spacing.two }} />}
    />
  );
}

export function ChipRow({ children }: { children: ReactNode }) {
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips}>
      {children}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, paddingBottom: Spacing.five },
  header: { gap: Spacing.two, marginBottom: Spacing.two },
  chips: { gap: Spacing.two },
  error: { color: Colors.danger, fontSize: 13 },
});
