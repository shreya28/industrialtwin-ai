import { useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { Button, Card, textStyles } from '@/components/ui';
import { Colors, Fonts, Radius, Spacing } from '@/constants/theme';
import { API_BASE_URL, ApiError, describeError } from '@/lib/api';
import { useAuth } from '@/lib/auth';

export default function LoginScreen() {
  const { signIn, state } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reason = state.status === 'signed_out' ? state.reason : null;

  const submit = async () => {
    if (!email.trim() || !password) {
      setError('Enter your email and password.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await signIn(email.trim(), password);
      setPassword('');
    } catch (err) {
      setError(
        err instanceof ApiError && err.network
          ? `${err.message}. Check your connection and that the app points at the right server.`
          : describeError(err),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <View style={styles.hero}>
          <Text style={styles.eyebrow}>INDUSTRIALTWIN AI</Text>
          <Text style={styles.heading}>Sign in</Text>
          <Text style={textStyles.muted}>Use the same account as the web dashboard.</Text>
        </View>

        {reason ? (
          <View style={styles.notice} accessibilityRole="alert">
            <Text style={styles.noticeText}>{reason}</Text>
          </View>
        ) : null}

        <Card>
          <Text style={styles.label}>Email</Text>
          <TextInput
            value={email}
            onChangeText={setEmail}
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="email"
            textContentType="username"
            keyboardType="email-address"
            placeholder="you@company.com"
            placeholderTextColor={Colors.textSecondary}
            style={styles.input}
            accessibilityLabel="Email"
            editable={!busy}
            returnKeyType="next"
          />
          <Text style={styles.label}>Password</Text>
          <TextInput
            value={password}
            onChangeText={setPassword}
            secureTextEntry
            autoComplete="current-password"
            textContentType="password"
            placeholder="Password"
            placeholderTextColor={Colors.textSecondary}
            style={styles.input}
            accessibilityLabel="Password"
            editable={!busy}
            returnKeyType="go"
            onSubmitEditing={submit}
          />
          {error ? (
            <Text style={styles.error} accessibilityRole="alert">
              {error}
            </Text>
          ) : null}
          <Button label="Sign in" onPress={submit} busy={busy} />
        </Card>

        <Text style={[textStyles.mono, styles.server]} numberOfLines={1}>
          Server: {API_BASE_URL}
        </Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1, backgroundColor: Colors.background },
  content: { flexGrow: 1, justifyContent: 'center', padding: Spacing.four, gap: Spacing.three },
  hero: { gap: Spacing.two },
  eyebrow: { color: Colors.accent, fontSize: 11, letterSpacing: 2, fontFamily: Fonts?.mono },
  heading: { color: Colors.text, fontSize: 28, fontWeight: '700' },
  label: { color: Colors.textSecondary, fontSize: 13 },
  input: {
    minHeight: 46,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.md,
    paddingHorizontal: Spacing.three,
    color: Colors.text,
    backgroundColor: Colors.surfaceRaised,
    fontSize: 16,
  },
  error: { color: Colors.danger, fontSize: 13 },
  notice: {
    padding: Spacing.three,
    borderRadius: Radius.md,
    borderWidth: 1,
    borderColor: 'rgba(245, 196, 81, 0.35)',
    backgroundColor: 'rgba(245, 196, 81, 0.10)',
  },
  noticeText: { color: Colors.text, fontSize: 14 },
  server: { textAlign: 'center' },
});
