import Constants from 'expo-constants';
import * as SecureStore from 'expo-secure-store';
import AsyncStorage from '@react-native-async-storage/async-storage';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { ActivityIndicator, Platform, StyleSheet, View } from 'react-native';
import { createApiClient, type DataClient } from '../api/client';
import { mockClient } from '../api/mock';
import { colors } from '../theme';

const BASE_URL_KEY = 'garmin.baseUrl';
const TOKEN_KEY = 'garmin.token';
const DEMO_KEY = 'garmin.demoMode';

export function guessBaseUrl(): string {
  if (Platform.OS === 'web') {
    if (typeof window !== 'undefined' && window.location?.hostname) {
      return `http://${window.location.hostname}:8765`;
    }
    return 'http://127.0.0.1:8765';
  }
  const hostUri = Constants.expoConfig?.hostUri;
  const host = typeof hostUri === 'string' ? hostUri.split(':')[0] : '';
  return host ? `http://${host}:8765` : 'http://127.0.0.1:8765';
}

async function readPlainValue(key: string): Promise<string | null> {
  try {
    return await AsyncStorage.getItem(key);
  } catch {
    return null;
  }
}

async function writePlainValue(key: string, value: string): Promise<void> {
  await AsyncStorage.setItem(key, value);
}

async function readSecretValue(key: string): Promise<string | null> {
  if (Platform.OS === 'web') return readPlainValue(key);
  try {
    return await SecureStore.getItemAsync(key);
  } catch {
    return readPlainValue(key);
  }
}

async function writeSecretValue(key: string, value: string): Promise<void> {
  if (Platform.OS === 'web') {
    await writePlainValue(key, value);
    return;
  }
  try {
    await SecureStore.setItemAsync(key, value);
  } catch {
    await writePlainValue(key, value);
  }
}

export interface SettingsValues {
  baseUrl: string;
  token: string;
  demoMode: boolean;
}

interface SettingsContextValue extends SettingsValues {
  hydrated: boolean;
  saveSettings: (values: SettingsValues) => Promise<void>;
  setDemoMode: (value: boolean) => Promise<void>;
}

const SettingsContext = createContext<SettingsContextValue | null>(null);

export function SettingsProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<SettingsValues & { hydrated: boolean }>({
    baseUrl: '',
    token: '',
    demoMode: true,
    hydrated: false,
  });

  useEffect(() => {
    let active = true;
    void (async () => {
      const [baseUrl, token, demo] = await Promise.all([
        readPlainValue(BASE_URL_KEY),
        readSecretValue(TOKEN_KEY),
        readPlainValue(DEMO_KEY),
      ]);
      if (!active) return;
      setState({
        baseUrl: (baseUrl ?? '').trim() || guessBaseUrl(),
        token: token ?? '',
        demoMode: demo === null ? true : demo === '1',
        hydrated: true,
      });
    })();
    return () => {
      active = false;
    };
  }, []);

  const saveSettings = useCallback(async (values: SettingsValues) => {
    const baseUrl = values.baseUrl.trim() || guessBaseUrl();
    const token = values.token.trim();
    await Promise.all([
      writePlainValue(BASE_URL_KEY, baseUrl),
      writeSecretValue(TOKEN_KEY, token),
      writePlainValue(DEMO_KEY, values.demoMode ? '1' : '0'),
    ]);
    setState({ baseUrl, token, demoMode: values.demoMode, hydrated: true });
  }, []);

  const setDemoMode = useCallback(async (value: boolean) => {
    await writePlainValue(DEMO_KEY, value ? '1' : '0');
    setState((current) => ({ ...current, demoMode: value }));
  }, []);

  const value = useMemo<SettingsContextValue>(
    () => ({
      ...state,
      saveSettings,
      setDemoMode,
    }),
    [state, saveSettings, setDemoMode],
  );

  if (!state.hydrated) {
    return (
      <View style={styles.loading}>
        <ActivityIndicator color={colors.primary} />
      </View>
    );
  }

  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export function useSettings(): SettingsContextValue {
  const value = useContext(SettingsContext);
  if (!value) throw new Error('useSettings must be used inside SettingsProvider');
  return value;
}

export function useDataClient(): DataClient {
  const { demoMode, baseUrl, token } = useSettings();
  return useMemo(() => {
    if (demoMode) return mockClient;
    return createApiClient({ baseUrl, token });
  }, [demoMode, baseUrl, token]);
}

const styles = StyleSheet.create({
  loading: {
    flex: 1,
    backgroundColor: colors.bg,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
