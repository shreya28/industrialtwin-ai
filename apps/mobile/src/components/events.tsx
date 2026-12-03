/** Status-change and note history for incidents and work orders, plus a note composer. */
import { useState } from 'react';
import { StyleSheet, Text, TextInput, View } from 'react-native';

import { Button, Card, textStyles } from '@/components/ui';
import { Colors, Radius, Spacing } from '@/constants/theme';
import { describeError } from '@/lib/api';
import { formatDateTime, titleCase } from '@/lib/format';
import type { TimelineEvent } from '@/lib/types';

export function eventSummary(e: TimelineEvent): string {
  if (e.from_status || e.to_status) {
    return `${titleCase(e.from_status ?? 'new')} → ${titleCase(e.to_status ?? '')}`;
  }
  return titleCase(e.kind);
}

export function EventList({ events }: { events: TimelineEvent[] }) {
  if (!events.length) return <Text style={textStyles.muted}>No history yet.</Text>;
  const sorted = [...events].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
  return (
    <View style={styles.list}>
      {sorted.map((e) => (
        <View key={e.id} style={styles.event} accessible accessibilityLabel={`${eventSummary(e)}, ${e.actor?.name ?? 'system'}, ${formatDateTime(e.at)}${e.note ? `, ${e.note}` : ''}`}>
          <View style={styles.dot} />
          <View style={styles.eventBody}>
            <Text style={textStyles.strong}>{eventSummary(e)}</Text>
            <Text style={textStyles.mono}>
              {formatDateTime(e.at)} · {e.actor?.name ?? 'System'}
            </Text>
            {e.note ? (
              <Text style={textStyles.body} selectable>
                {e.note}
              </Text>
            ) : null}
          </View>
        </View>
      ))}
    </View>
  );
}

export function TextArea({
  value,
  onChange,
  placeholder,
  label,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  label: string;
}) {
  return (
    <TextInput
      value={value}
      onChangeText={onChange}
      placeholder={placeholder}
      placeholderTextColor={Colors.textSecondary}
      multiline
      maxLength={4000}
      style={styles.input}
      accessibilityLabel={label}
      textAlignVertical="top"
    />
  );
}

/** Add a note; `onSubmit` posts it and throws on failure. */
export function NoteComposer({ onSubmit }: { onSubmit: (note: string) => Promise<void> }) {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await onSubmit(note.trim());
      setNote('');
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card>
      <TextArea value={note} onChange={setNote} placeholder="Add an investigation note" label="Note" />
      {error ? (
        <Text style={styles.error} accessibilityLiveRegion="assertive">
          {error}
        </Text>
      ) : null}
      <Button label="Add note" onPress={submit} busy={busy} disabled={!note.trim()} />
    </Card>
  );
}

const styles = StyleSheet.create({
  list: { gap: Spacing.three },
  event: { flexDirection: 'row', gap: Spacing.two },
  dot: { width: 8, height: 8, borderRadius: 4, backgroundColor: Colors.accent, marginTop: 6 },
  eventBody: { flex: 1, gap: 2 },
  input: {
    minHeight: 88,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.md,
    padding: Spacing.two,
    color: Colors.text,
    backgroundColor: Colors.background,
    fontSize: 14,
  },
  error: { color: Colors.danger, fontSize: 13 },
});
