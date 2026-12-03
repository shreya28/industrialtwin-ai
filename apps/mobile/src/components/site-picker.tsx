import { ScrollView, StyleSheet } from 'react-native';

import { Chip } from '@/components/ui';
import { Spacing } from '@/constants/theme';
import { useSite } from '@/lib/site';

/** Horizontal site filter. Hidden when the user can reach a single site. */
export function SitePicker() {
  const { siteId, sites, setSiteId } = useSite();
  if (sites.length < 2) return null;
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      contentContainerStyle={styles.row}
      accessibilityLabel="Choose a site">
      <Chip label="All sites" selected={siteId === null} onPress={() => setSiteId(null)} />
      {sites.map((s) => (
        <Chip
          key={s.id}
          label={s.archived ? `${s.code} (archived)` : s.code}
          selected={siteId === s.id}
          onPress={() => setSiteId(s.id)}
        />
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({ row: { gap: Spacing.two, paddingVertical: 2 } });
