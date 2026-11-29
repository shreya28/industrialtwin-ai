import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { StatusCard } from '@/components/status-card';
import { Colors, Fonts, Radius, Spacing } from '@/constants/theme';

const CAPABILITIES = [
  { title: 'Telemetry ingestion', body: 'MQTT sensor stream from the simulator into TimescaleDB.' },
  { title: 'Anomaly detection', body: 'Isolation Forest baseline and LSTM autoencoder.' },
  { title: 'Predictive maintenance', body: 'Remaining-useful-life estimates explained with SHAP.' },
  { title: 'Field alerts', body: 'Push notifications for anomalies on assigned assets.' },
] as const;

export default function OverviewScreen() {
  return (
    <ScrollView
      style={{ backgroundColor: Colors.background }}
      contentContainerStyle={styles.content}
      contentInsetAdjustmentBehavior="automatic">
      <View style={styles.hero}>
        <Text style={styles.eyebrow}>FIELD COMPANION</Text>
        <Text style={styles.heading}>Plant overview</Text>
        <Text style={styles.body}>
          Monitor equipment health and respond to anomalies from the plant floor. Running on simulated
          sensor data.
        </Text>
      </View>

      <StatusCard />

      <Text style={styles.sectionTitle}>Capabilities</Text>
      {CAPABILITIES.map((c) => (
        <View key={c.title} style={styles.capability}>
          <View style={{ flex: 1, gap: 4 }}>
            <Text style={styles.capTitle}>{c.title}</Text>
            <Text style={styles.capBody}>{c.body}</Text>
          </View>
          <Text style={styles.badge}>IN DEV</Text>
        </View>
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
  hero: { gap: Spacing.two, paddingVertical: Spacing.two },
  eyebrow: { color: Colors.accent, fontSize: 11, letterSpacing: 2, fontFamily: Fonts?.mono },
  heading: { color: Colors.text, fontSize: 26, fontWeight: '700', fontFamily: Fonts?.sans },
  body: { color: Colors.textSecondary, fontSize: 14, lineHeight: 20 },
  sectionTitle: { color: Colors.text, fontSize: 14, fontWeight: '600', marginTop: Spacing.two },
  capability: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: Spacing.three,
    padding: Spacing.three,
    backgroundColor: Colors.surface,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.md,
  },
  capTitle: { color: Colors.text, fontSize: 14, fontWeight: '600' },
  capBody: { color: Colors.textSecondary, fontSize: 12, lineHeight: 17 },
  badge: {
    color: Colors.textSecondary,
    fontSize: 10,
    fontFamily: Fonts?.mono,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.sm,
    paddingHorizontal: 6,
    paddingVertical: 3,
    overflow: 'hidden',
  },
});
