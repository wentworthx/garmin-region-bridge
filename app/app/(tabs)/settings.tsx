import { Ionicons } from '@expo/vector-icons';
import Constants from 'expo-constants';
import { useState } from 'react';
import {
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';
import {
  Button,
  Card,
  DemoBadge,
  PageHeader,
  Screen,
  SectionHeader,
  tint,
} from '../../src/components/ui';
import { createApiClient, errorMessage } from '../../src/api/client';
import { formatInteger } from '../../src/lib/format';
import { guessBaseUrl, useSettings } from '../../src/store/settings';
import { colors, radius, spacing } from '../../src/theme';
import type { HealthResponse } from '../../src/types';

interface TestResult {
  ok: boolean;
  message: string;
  ms?: number;
  health?: HealthResponse;
}

export default function SettingsScreen() {
  const { baseUrl, token, demoMode, saveSettings, setDemoMode } = useSettings();
  const [draftBaseUrl, setDraftBaseUrl] = useState(baseUrl);
  const [draftToken, setDraftToken] = useState(token);
  const [showToken, setShowToken] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<TestResult | null>(null);

  const appVersion = Constants.expoConfig?.version ?? '1.0.0';

  const save = async () => {
    setSaving(true);
    setNotice(null);
    try {
      await saveSettings({ baseUrl: draftBaseUrl, token: draftToken, demoMode });
      setNotice('设置已保存');
    } finally {
      setSaving(false);
    }
  };

  const testConnection = async () => {
    setTesting(true);
    setTestResult(null);
    setNotice(null);
    const startedAt = Date.now();
    try {
      const client = createApiClient({ baseUrl: draftBaseUrl, token: draftToken });
      const health = await client.health();
      setTestResult({
        ok: true,
        message: '连接成功',
        ms: Date.now() - startedAt,
        health,
      });
    } catch (testError) {
      setTestResult({ ok: false, message: errorMessage(testError) });
    } finally {
      setTesting(false);
    }
  };

  const toggleDemo = (value: boolean) => {
    void setDemoMode(value);
    setNotice(value ? '已切换到演示数据' : '已切换到真实 API');
  };

  return (
    <Screen>
      <PageHeader
        title="设置"
        subtitle="API 连接与演示模式"
        right={demoMode ? <DemoBadge /> : undefined}
      />
      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        showsVerticalScrollIndicator={false}
      >
        <SectionHeader title="API 连接" />
        <Card style={styles.formCard}>
          <View style={styles.labelRow}>
            <Text style={styles.inputLabel}>Base URL</Text>
            <Pressable
              onPress={() => setDraftBaseUrl(guessBaseUrl())}
              hitSlop={8}
            >
              <Text style={styles.inlineAction}>自动检测</Text>
            </Pressable>
          </View>
          <TextInput
            value={draftBaseUrl}
            onChangeText={setDraftBaseUrl}
            placeholder="http://192.168.1.10:8765"
            placeholderTextColor={colors.muted}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="url"
            style={styles.input}
          />
          <Text style={styles.hint}>
            手机与 Mac 需在同一局域网。默认从 Expo Metro 地址推导，使用 8765 端口。
          </Text>

          <View style={[styles.labelRow, { marginTop: 16 }]}>
            <Text style={styles.inputLabel}>Bearer Token</Text>
            <View style={styles.tokenActions}>
              <Pressable onPress={() => setShowToken((current) => !current)} hitSlop={8}>
                <Ionicons
                  name={showToken ? 'eye-off-outline' : 'eye-outline'}
                  size={16}
                  color={colors.textSecondary}
                />
              </Pressable>
              <Pressable onPress={() => setDraftToken('')} hitSlop={8}>
                <Text style={styles.inlineActionMuted}>清除</Text>
              </Pressable>
            </View>
          </View>
          <TextInput
            value={draftToken}
            onChangeText={setDraftToken}
            placeholder="粘贴 ~/.garmin-bridge/api-token 的内容"
            placeholderTextColor={colors.muted}
            autoCapitalize="none"
            autoCorrect={false}
            secureTextEntry={!showToken}
            style={[styles.input, styles.inputMono]}
          />
          <Text style={styles.hint}>
            Token 仅保存在本机 SecureStore（Web 预览使用 localStorage），不会写入代码或日志。
          </Text>

          <View style={styles.buttonRow}>
            <Button
              label="测试连接"
              variant="secondary"
              icon="pulse-outline"
              loading={testing}
              onPress={() => void testConnection()}
              style={styles.flexButton}
            />
            <Button
              label="保存设置"
              icon="checkmark"
              loading={saving}
              onPress={() => void save()}
              style={styles.flexButton}
            />
          </View>

          {notice ? (
            <View style={styles.noticeRow}>
              <Ionicons name="checkmark-circle" size={15} color={colors.primary} />
              <Text style={styles.noticeText}>{notice}</Text>
            </View>
          ) : null}

          {testResult ? (
            <View
              style={[
                styles.testBox,
                {
                  borderColor: tint(testResult.ok ? colors.primary : colors.red, '44'),
                  backgroundColor: tint(testResult.ok ? colors.primary : colors.red, '0F'),
                },
              ]}
            >
              <View style={styles.testTitleRow}>
                <Ionicons
                  name={testResult.ok ? 'checkmark-circle' : 'alert-circle'}
                  size={16}
                  color={testResult.ok ? colors.primary : colors.red}
                />
                <Text
                  style={[
                    styles.testTitle,
                    { color: testResult.ok ? colors.primary : colors.red },
                  ]}
                >
                  {testResult.ok ? '连接成功' : '连接失败'}
                  {testResult.ok && testResult.ms !== undefined
                    ? ` · ${testResult.ms} ms`
                    : ''}
                </Text>
              </View>
              {testResult.ok && testResult.health ? (
                <Text style={styles.testMeta}>
                  {testResult.health.service} {testResult.health.version} · 活动{' '}
                  {formatInteger(testResult.health.data.activities)} · 记录{' '}
                  {formatInteger(testResult.health.data.records)} · 每日指标{' '}
                  {formatInteger(testResult.health.data.daily_metrics)}
                  {'\n'}
                  同步服务：
                  {testResult.health.sync?.paused ? '已暂停' : '正常'}
                </Text>
              ) : (
                <Text style={styles.testMeta}>{testResult.message}</Text>
              )}
            </View>
          ) : null}
        </Card>

        <SectionHeader title="演示模式" />
        <Card style={styles.demoCard}>
          <View style={styles.demoInfo}>
            <Text style={styles.demoTitle}>使用内置演示数据</Text>
            <Text style={styles.demoDescription}>
              无需 API，直接预览 Dashboard、活动列表、详情、图表与同步页。开启后不会发起任何网络请求。
            </Text>
          </View>
          <Switch
            value={demoMode}
            onValueChange={toggleDemo}
            trackColor={{ false: colors.borderStrong, true: tint(colors.primary, '66') }}
            thumbColor={demoMode ? colors.primary : colors.textSecondary}
            ios_backgroundColor={colors.borderStrong}
          />
        </Card>

        <SectionHeader title="连接提示" />
        <Card style={styles.tipsCard}>
          <View style={styles.tipRow}>
            <Ionicons name="desktop-outline" size={15} color={colors.blue} />
            <Text style={styles.tipText}>
              Mac 上确认 API 监听 <Text style={styles.mono}>127.0.0.1:8765</Text>
              （手机访问需用 <Text style={styles.mono}>--lan</Text> 显式开启），可用{' '}
              <Text style={styles.mono}>./api/curl.sh /health</Text> 自检。
            </Text>
          </View>
          <View style={styles.tipRow}>
            <Ionicons name="wifi-outline" size={15} color={colors.primary} />
            <Text style={styles.tipText}>
              iPhone 与 Mac 必须同一 Wi-Fi；IP 变化时点“自动检测”或手动修改 Base URL。
            </Text>
          </View>
          <View style={styles.tipRow}>
            <Ionicons name="key-outline" size={15} color={colors.amber} />
            <Text style={styles.tipText}>
              Token 从 <Text style={styles.mono}>~/.garmin-bridge/api-token</Text>{' '}
              读取，不要提交到 git 或发到聊天中。
            </Text>
          </View>
          <View style={styles.tipRow}>
            <Ionicons name="shield-checkmark-outline" size={15} color={colors.purple} />
            <Text style={styles.tipText}>
              iPhone 首次访问局域网 API 会弹出“本地网络”权限，请选择允许。
            </Text>
          </View>
        </Card>

        <SectionHeader title="关于" />
        <Card style={styles.aboutCard}>
          <View style={styles.aboutRow}>
            <Text style={styles.aboutLabel}>App 版本</Text>
            <Text style={styles.aboutValue}>{appVersion}</Text>
          </View>
          <View style={styles.aboutRow}>
            <Text style={styles.aboutLabel}>API 契约</Text>
            <Text style={styles.aboutValue}>OpenAPI 3.0.3 · m3</Text>
          </View>
          <View style={styles.aboutRow}>
            <Text style={styles.aboutLabel}>运行环境</Text>
            <Text style={styles.aboutValue}>Expo SDK 58 · Expo Go</Text>
          </View>
          <View style={styles.aboutRow}>
            <Text style={styles.aboutLabel}>图表</Text>
            <Text style={styles.aboutValue}>react-native-svg（无原生编译）</Text>
          </View>
        </Card>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  content: {
    paddingHorizontal: spacing.page,
    paddingBottom: 40,
  },
  formCard: {
    gap: 8,
  },
  labelRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  inputLabel: {
    color: colors.textSecondary,
    fontSize: 12,
    fontWeight: '600',
  },
  inlineAction: {
    color: colors.primary,
    fontSize: 11.5,
    fontWeight: '600',
  },
  inlineActionMuted: {
    color: colors.muted,
    fontSize: 11.5,
  },
  tokenActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
  },
  input: {
    backgroundColor: colors.cardAlt,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.borderStrong,
    borderRadius: radius.md,
    paddingHorizontal: 12,
    paddingVertical: 12,
    color: colors.text,
    fontSize: 13.5,
  },
  inputMono: {
    fontFamily: Platform.select({ ios: 'Menlo', android: 'monospace', default: 'monospace' }),
    fontSize: 12,
  },
  hint: {
    color: colors.muted,
    fontSize: 10.5,
    lineHeight: 15,
  },
  buttonRow: {
    flexDirection: 'row',
    gap: 10,
    marginTop: 10,
  },
  flexButton: {
    flex: 1,
  },
  noticeRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: 6,
  },
  noticeText: {
    color: colors.primary,
    fontSize: 11.5,
  },
  testBox: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.md,
    padding: 12,
    gap: 6,
    marginTop: 6,
  },
  testTitleRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  testTitle: {
    fontSize: 12.5,
    fontWeight: '700',
  },
  testMeta: {
    color: colors.textSecondary,
    fontSize: 10.5,
    lineHeight: 16,
  },
  demoCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
  },
  demoInfo: {
    flex: 1,
    gap: 4,
  },
  demoTitle: {
    color: colors.text,
    fontSize: 14,
    fontWeight: '700',
  },
  demoDescription: {
    color: colors.muted,
    fontSize: 11,
    lineHeight: 16,
  },
  tipsCard: {
    gap: 14,
  },
  tipRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 10,
  },
  tipText: {
    flex: 1,
    color: colors.textSecondary,
    fontSize: 11.5,
    lineHeight: 17,
  },
  mono: {
    fontFamily: Platform.select({ ios: 'Menlo', android: 'monospace', default: 'monospace' }),
    color: colors.text,
    fontSize: 11,
  },
  aboutCard: {
    gap: 12,
  },
  aboutRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
  },
  aboutLabel: {
    color: colors.muted,
    fontSize: 11.5,
  },
  aboutValue: {
    color: colors.textSecondary,
    fontSize: 11.5,
    textAlign: 'right',
    flexShrink: 1,
  },
});
