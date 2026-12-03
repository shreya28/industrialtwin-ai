import { Tabs } from 'expo-router';

import { HeaderButtons } from '@/components/header-buttons';
import { Icon } from '@/components/icon';
import { Colors } from '@/constants/theme';

export default function TabsLayout() {
  return (
    <Tabs
      screenOptions={{
        headerShadowVisible: false,
        headerStyle: { backgroundColor: Colors.background },
        headerTintColor: Colors.text,
        tabBarStyle: { backgroundColor: Colors.surface, borderTopColor: Colors.border },
        tabBarActiveTintColor: Colors.accent,
        tabBarInactiveTintColor: Colors.textSecondary,
        sceneStyle: { backgroundColor: Colors.background },
        headerRight: () => <HeaderButtons />,
      }}>
      <Tabs.Screen
        name="index"
        options={{ title: 'Dashboard', tabBarIcon: ({ color }) => <Icon name="dashboard" color={color} /> }}
      />
      <Tabs.Screen
        name="machines"
        options={{ title: 'Machines', tabBarIcon: ({ color }) => <Icon name="machines" color={color} /> }}
      />
      <Tabs.Screen
        name="alerts"
        options={{ title: 'Alerts', tabBarIcon: ({ color }) => <Icon name="alerts" color={color} /> }}
      />
      <Tabs.Screen
        name="maintenance"
        options={{ title: 'Maintenance', tabBarIcon: ({ color }) => <Icon name="maintenance" color={color} /> }}
      />
      <Tabs.Screen
        name="copilot"
        options={{ title: 'Copilot', tabBarIcon: ({ color }) => <Icon name="copilot" color={color} /> }}
      />
    </Tabs>
  );
}
