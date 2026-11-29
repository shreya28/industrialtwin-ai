import { DarkTheme, Stack, ThemeProvider } from 'expo-router';
import { StatusBar } from 'expo-status-bar';

import { Colors } from '@/constants/theme';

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
    <ThemeProvider value={theme}>
      <StatusBar style="light" />
      <Stack screenOptions={{ headerShadowVisible: false, headerTintColor: Colors.text }}>
        <Stack.Screen name="index" options={{ title: 'IndustrialTwin AI' }} />
      </Stack>
    </ThemeProvider>
  );
}
