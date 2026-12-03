import type { ColorValue } from 'react-native';
import { type AndroidSymbol, type SFSymbol, SymbolView } from 'expo-symbols';

import { Colors } from '@/constants/theme';

/** Named icons used by the app: one SF Symbol (iOS) and one Material Symbol (Android/web). */
const ICONS = {
  dashboard: { ios: 'square.grid.2x2', android: 'dashboard' },
  machines: { ios: 'gearshape.2', android: 'precision_manufacturing' },
  alerts: { ios: 'bell.badge', android: 'notifications' },
  maintenance: { ios: 'wrench.and.screwdriver', android: 'build' },
  copilot: { ios: 'sparkles', android: 'smart_toy' },
  settings: { ios: 'gearshape', android: 'settings' },
  warning: { ios: 'exclamationmark.triangle', android: 'warning' },
  offline: { ios: 'wifi.slash', android: 'wifi_off' },
  chevron: { ios: 'chevron.right', android: 'chevron_right' },
  search: { ios: 'magnifyingglass', android: 'search' },
  inbox: { ios: 'tray', android: 'notifications' },
} as const satisfies Record<string, { ios: SFSymbol; android: AndroidSymbol }>;

export type IconName = keyof typeof ICONS;

export function Icon({ name, color = Colors.text, size = 22 }: { name: IconName; color?: ColorValue; size?: number }) {
  const icon = ICONS[name];
  return (
    <SymbolView
      name={{ ios: icon.ios, android: icon.android, web: icon.android }}
      tintColor={color}
      size={size}
      accessibilityElementsHidden
      importantForAccessibility="no"
    />
  );
}
