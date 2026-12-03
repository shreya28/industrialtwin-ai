import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Colors, Fonts, Radius, Spacing } from '@/constants/theme';

type Props = { label: string; value: string; tone?: string; hint?: string; onPress?: () => void };

/** A tappable number tile. */
export function Stat({ label, value, tone = Colors.text, hint, onPress }: Props) {
  const body = (
    <>
      <Text style={styles.label} numberOfLines={1}>
        {label}
      </Text>
      <Text style={[styles.value, { color: tone }]}>{value}</Text>
      {hint ? (
        <Text style={styles.hint} numberOfLines={1}>
          {hint}
        </Text>
      ) : null}
    </>
  );
  if (!onPress) {
    return (
      <View style={styles.tile} accessible accessibilityLabel={`${label}: ${value}${hint ? `, ${hint}` : ''}`}>
        {body}
      </View>
    );
  }
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={`${label}: ${value}${hint ? `, ${hint}` : ''}`}
      style={({ pressed }) => [styles.tile, pressed && { opacity: 0.7 }]}>
      {body}
    </Pressable>
  );
}

export function StatGrid({ children }: { children: React.ReactNode }) {
  return <View style={styles.grid}>{children}</View>;
}

const styles = StyleSheet.create({
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: Spacing.two },
  tile: {
    flexGrow: 1,
    flexBasis: '46%',
    minHeight: 84,
    padding: Spacing.three,
    gap: 2,
    backgroundColor: Colors.surface,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.lg,
  },
  label: { color: Colors.textSecondary, fontSize: 12 },
  value: { fontSize: 24, fontWeight: '700', fontFamily: Fonts?.sans },
  hint: { color: Colors.textSecondary, fontSize: 11 },
});
