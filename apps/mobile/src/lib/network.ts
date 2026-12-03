/** Device connectivity, for the offline banner and for deciding when to retry. */
import NetInfo, { type NetInfoState } from '@react-native-community/netinfo';
import { useEffect, useState } from 'react';

export function isOnline(state: Pick<NetInfoState, 'isConnected' | 'isInternetReachable'>): boolean {
  // isInternetReachable is null while unknown: treat unknown as online and let requests decide.
  return state.isConnected !== false && state.isInternetReachable !== false;
}

export function useOnline(): boolean {
  const [online, setOnline] = useState(true);
  useEffect(() => NetInfo.addEventListener((s) => setOnline(isOnline(s))), []);
  return online;
}
