/** Reusable building blocks: cards, badges, buttons, state views. Accessible by default. */
import type { ReactNode } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  type TextStyle,
  View,
  type ViewStyle,
} from 'react-native';

import { Colors, Fonts, Radius, Spacing } from '@/constants/theme';

export function Card({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  return <View style={[styles.card, style]}>{children}</View>;
}

export function SectionTitle({ children, right }: { children: string; right?: ReactNode }) {
  return (
    <View style={styles.sectionRow}>
      <Text style={styles.section} accessibilityRole="header">
        {children}
      </Text>
      {right}
    </View>
  );
}

const TONES = {
  neutral: { fg: Colors.textSecondary, bg: 'rgba(154, 169, 194, 0.12)' },
  info: { fg: Colors.primary, bg: 'rgba(79, 156, 247, 0.14)' },
  success: { fg: Colors.success, bg: 'rgba(52, 211, 153, 0.14)' },
  warning: { fg: Colors.warning, bg: 'rgba(245, 196, 81, 0.14)' },
  danger: { fg: Colors.danger, bg: 'rgba(242, 102, 91, 0.16)' },
} as const;
export type Tone = keyof typeof TONES;

export function Badge({ label, tone = 'neutral' }: { label: string; tone?: Tone }) {
  const t = TONES[tone];
  return (
    <View style={[styles.badge, { backgroundColor: t.bg }]}>
      <Text style={[styles.badgeText, { color: t.fg }]}>{label}</Text>
    </View>
  );
}

export function severityTone(severity: string | null | undefined): Tone {
  switch (severity) {
    case 'critical':
    case 'high':
      return 'danger';
    case 'warning':
    case 'medium':
      return 'warning';
    case 'info':
    case 'low':
      return 'info';
    default:
      return 'neutral';
  }
}

export function stateTone(state: string | null | undefined): Tone {
  switch (state) {
    case 'running':
    case 'normal':
    case 'ok':
    case 'resolved':
    case 'completed':
    case 'closed':
      return 'success';
    case 'idle':
    case 'warning':
    case 'degraded':
    case 'acknowledged':
    case 'in_progress':
    case 'investigating':
      return 'warning';
    case 'fault':
    case 'critical':
    case 'offline':
    case 'open':
    case 'active':
      return 'danger';
    default:
      return 'neutral';
  }
}

export function priorityTone(priority: string | null | undefined): Tone {
  if (priority === 'urgent' || priority === 'high') return 'danger';
  if (priority === 'medium') return 'warning';
  return 'info';
}

type ButtonProps = {
  label: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary' | 'danger';
  disabled?: boolean;
  busy?: boolean;
  accessibilityHint?: string;
  style?: ViewStyle;
};

export function Button({
  label,
  onPress,
  variant = 'primary',
  disabled,
  busy,
  accessibilityHint,
  style,
}: ButtonProps) {
  const inactive = disabled || busy;
  const bg =
    variant === 'primary' ? Colors.primary : variant === 'danger' ? Colors.danger : 'transparent';
  const fg = variant === 'secondary' ? Colors.text : '#06101f';
  return (
    <Pressable
      onPress={onPress}
      disabled={inactive}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={accessibilityHint}
      accessibilityState={{ disabled: !!inactive, busy: !!busy }}
      hitSlop={6}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: bg, opacity: inactive ? 0.5 : pressed ? 0.75 : 1 },
        variant === 'secondary' && styles.buttonSecondary,
        style,
      ]}>
      {busy ? (
        <ActivityIndicator color={fg} />
      ) : (
        <Text style={[styles.buttonText, { color: fg }]}>{label}</Text>
      )}
    </Pressable>
  );
}

export function Chip({
  label,
  selected,
  onPress,
}: {
  label: string;
  selected: boolean;
  onPress: () => void;
}) {
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ selected }}
      hitSlop={4}
      style={[styles.chip, selected && styles.chipSelected]}>
      <Text style={[styles.chipText, selected && { color: Colors.background }]}>{label}</Text>
    </Pressable>
  );
}

export function LoadingView({ label = 'Loading…' }: { label?: string }) {
  return (
    <View style={styles.center} accessibilityLiveRegion="polite">
      <ActivityIndicator color={Colors.accent} />
      <Text style={styles.muted}>{label}</Text>
    </View>
  );
}

export function ErrorView({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <View style={styles.center} accessibilityLiveRegion="assertive">
      <Text style={styles.errorTitle}>Something went wrong</Text>
      <Text style={styles.muted}>{message}</Text>
      {onRetry ? <Button label="Try again" onPress={onRetry} variant="secondary" /> : null}
    </View>
  );
}

export function EmptyView({ title, body }: { title: string; body?: string }) {
  return (
    <View style={styles.center}>
      <Text style={styles.emptyTitle}>{title}</Text>
      {body ? <Text style={styles.muted}>{body}</Text> : null}
    </View>
  );
}

export function KeyValue({ label, value, valueStyle }: { label: string; value: string; valueStyle?: TextStyle }) {
  return (
    <View style={styles.kv}>
      <Text style={styles.kvLabel}>{label}</Text>
      <Text style={[styles.kvValue, valueStyle]} selectable>
        {value}
      </Text>
    </View>
  );
}

export const textStyles = StyleSheet.create({
  title: { color: Colors.text, fontSize: 20, fontWeight: '700', fontFamily: Fonts?.sans },
  body: { color: Colors.text, fontSize: 14, lineHeight: 20 },
  muted: { color: Colors.textSecondary, fontSize: 13, lineHeight: 18 },
  mono: { color: Colors.textSecondary, fontSize: 12, fontFamily: Fonts?.mono },
  strong: { color: Colors.text, fontSize: 15, fontWeight: '600' },
});

const styles = StyleSheet.create({
  card: {
    backgroundColor: Colors.surface,
    borderColor: Colors.border,
    borderWidth: 1,
    borderRadius: Radius.lg,
    padding: Spacing.three,
    gap: Spacing.two,
  },
  sectionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginTop: Spacing.two,
  },
  section: { color: Colors.text, fontSize: 15, fontWeight: '600' },
  badge: { borderRadius: Radius.sm, paddingHorizontal: 8, paddingVertical: 3, alignSelf: 'flex-start' },
  badgeText: { fontSize: 11, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 0.4 },
  button: {
    minHeight: 44,
    borderRadius: Radius.md,
    paddingHorizontal: Spacing.three,
    alignItems: 'center',
    justifyContent: 'center',
  },
  buttonSecondary: { borderWidth: 1, borderColor: Colors.border },
  buttonText: { fontSize: 15, fontWeight: '600' },
  chip: {
    minHeight: 36,
    justifyContent: 'center',
    paddingHorizontal: 12,
    borderRadius: 18,
    borderWidth: 1,
    borderColor: Colors.border,
    backgroundColor: Colors.surface,
  },
  chipSelected: { backgroundColor: Colors.accent, borderColor: Colors.accent },
  chipText: { color: Colors.text, fontSize: 13, fontWeight: '500' },
  center: { padding: Spacing.four, alignItems: 'center', justifyContent: 'center', gap: Spacing.two },
  muted: { color: Colors.textSecondary, fontSize: 13, textAlign: 'center', lineHeight: 18 },
  errorTitle: { color: Colors.danger, fontSize: 15, fontWeight: '600' },
  emptyTitle: { color: Colors.text, fontSize: 15, fontWeight: '600' },
  kv: { flexDirection: 'row', justifyContent: 'space-between', gap: Spacing.three, paddingVertical: 4 },
  kvLabel: { color: Colors.textSecondary, fontSize: 13 },
  kvValue: { color: Colors.text, fontSize: 13, flexShrink: 1, textAlign: 'right' },
});
