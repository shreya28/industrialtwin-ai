import { Platform } from 'react-native';

/** Dark industrial palette — mirrors the web app's tokens (apps/web/src/app/globals.css). */
export const Colors = {
  background: '#0b1222',
  surface: '#111b30',
  surfaceRaised: '#16223b',
  border: 'rgba(170, 196, 235, 0.12)',
  text: '#eaf0f8',
  textSecondary: '#9aa9c2',
  primary: '#4f9cf7',
  accent: '#38d3f5',
  success: '#34d399',
  warning: '#f5c451',
  danger: '#f2665b',
} as const;

export const Fonts = Platform.select({
  ios: { sans: 'system-ui', mono: 'ui-monospace' },
  web: { sans: 'Inter, ui-sans-serif, system-ui, sans-serif', mono: 'ui-monospace, Menlo, monospace' },
  default: { sans: 'normal', mono: 'monospace' },
});

export const Spacing = {
  one: 4,
  two: 8,
  three: 16,
  four: 24,
  five: 32,
} as const;

export const Radius = { sm: 6, md: 10, lg: 14 } as const;
