import { DarkTheme, Stack, ThemeProvider } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import type { ReactNode } from 'react';
import { View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { PushBridge } from '@/components/push-bridge';
import { LoadingView } from '@/components/ui';
import { Colors } from '@/constants/theme';
import { AuthProvider, useAuth } from '@/lib/auth';
import { LiveProvider } from '@/lib/live';
import { SiteProvider } from '@/lib/site';

const theme = {
  ...DarkTheme,
  colors: {
    ...DarkTheme.colors,
    background: Colors.background,
    card: Colors.background,
    border: Colors.border,
    primary: Colors.accent,
    text: Colors.text,
  },
};

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <ThemeProvider value={theme}>
        <StatusBar style="light" />
        <AuthProvider>
          <Root />
        </AuthProvider>
      </ThemeProvider>
    </SafeAreaProvider>
  );
}

function SignedInProviders({ signedIn, children }: { signedIn: boolean; children: ReactNode }) {
  return signedIn ? <SiteProvider>{children}</SiteProvider> : <>{children}</>;
}

function Root() {
  const { state } = useAuth();
  if (state.status === 'loading') {
    return (
      <View style={{ flex: 1, backgroundColor: Colors.background, justifyContent: 'center' }}>
        <LoadingView label="Restoring your session…" />
      </View>
    );
  }
  const signedIn = state.status === 'signed_in';
  return (
    <LiveProvider token={signedIn ? state.token : null}>
      <SignedInProviders signedIn={signedIn}>
        <PushBridge />
        <Stack
          screenOptions={{
            headerShadowVisible: false,
            headerTintColor: Colors.text,
            headerStyle: { backgroundColor: Colors.background },
            contentStyle: { backgroundColor: Colors.background },
          }}>
          <Stack.Protected guard={!signedIn}>
            <Stack.Screen name="login" options={{ headerShown: false }} />
          </Stack.Protected>
          <Stack.Protected guard={signedIn}>
            <Stack.Screen name="(tabs)" options={{ headerShown: false, title: 'Back' }} />
            <Stack.Screen name="machines/[id]" options={{ title: 'Machine' }} />
            <Stack.Screen name="alerts/[id]" options={{ title: 'Alert' }} />
            <Stack.Screen name="incidents/[id]" options={{ title: 'Incident' }} />
            <Stack.Screen name="work-orders/[id]" options={{ title: 'Work order' }} />
            <Stack.Screen name="notifications" options={{ title: 'Notifications' }} />
            <Stack.Screen name="settings" options={{ title: 'Account & settings' }} />
          </Stack.Protected>
        </Stack>
      </SignedInProviders>
    </LiveProvider>
  );
}
