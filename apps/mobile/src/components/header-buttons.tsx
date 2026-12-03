import { router } from 'expo-router';
import { Pressable, StyleSheet, View } from 'react-native';

import { Icon } from '@/components/icon';
import { LiveIndicator } from '@/components/status-banner';
import { Spacing } from '@/constants/theme';

/** Live status, notification inbox and settings, shown in the tab headers. */
export function HeaderButtons() {
  return (
    <View style={styles.row}>
      <LiveIndicator />
      <Pressable
        onPress={() => router.push('/notifications')}
        accessibilityRole="button"
        accessibilityLabel="Notifications"
        hitSlop={10}
        style={styles.button}>
        <Icon name="inbox" />
      </Pressable>
      <Pressable
        onPress={() => router.push('/settings')}
        accessibilityRole="button"
        accessibilityLabel="Account and settings"
        hitSlop={10}
        style={styles.button}>
        <Icon name="settings" />
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two, marginRight: Spacing.three },
  button: { minWidth: 36, minHeight: 36, alignItems: 'center', justifyContent: 'center' },
});
