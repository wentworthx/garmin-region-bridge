import DateTimePicker, {
  type DateTimePickerEvent,
} from '@react-native-community/datetimepicker';
import { Ionicons } from '@expo/vector-icons';
import { useState } from 'react';
import {
  Modal,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { colors, radius } from '../theme';
import type { DateTimeFieldProps } from './DateTimeField.types';

export type { DateTimeFieldProps };

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

function parseValue(value: string, mode: 'date' | 'time'): Date {
  if (mode === 'time') {
    const match = /^(\d{1,2}):(\d{2})/.exec(value);
    const date = new Date();
    if (match) {
      date.setHours(Number(match[1]), Number(match[2]), 0, 0);
    } else {
      date.setHours(12, 0, 0, 0);
    }
    return date;
  }
  const date = new Date(`${value}T12:00:00`);
  return Number.isNaN(date.getTime()) ? new Date() : date;
}

function formatValue(date: Date, mode: 'date' | 'time'): string {
  if (mode === 'time') {
    return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export function DateTimeField({
  label,
  value,
  onChange,
  mode,
  placeholder,
  minimumDate,
  maximumDate,
  style,
}: DateTimeFieldProps) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Date>(() => parseValue(value, mode));

  const openPicker = () => {
    setDraft(parseValue(value, mode));
    setOpen(true);
  };

  const handleChange = (event: DateTimePickerEvent, selected?: Date) => {
    if (event.type === 'dismissed') return;
    if (selected) setDraft(selected);
  };

  return (
    <View style={[styles.container, style]}>
      {label ? <Text style={styles.label}>{label}</Text> : null}
      <Pressable
        onPress={openPicker}
        style={({ pressed }) => [styles.input, pressed && { opacity: 0.75 }]}
      >
        <Text style={[styles.value, !value && styles.placeholder]}>
          {value || placeholder || (mode === 'date' ? 'YYYY-MM-DD' : 'HH:MM')}
        </Text>
        <Ionicons
          name={mode === 'date' ? 'calendar-outline' : 'time-outline'}
          size={17}
          color={colors.muted}
        />
      </Pressable>

      <Modal
        visible={open}
        transparent
        animationType="fade"
        onRequestClose={() => setOpen(false)}
      >
        <View style={styles.overlay}>
          <Pressable style={styles.backdrop} onPress={() => setOpen(false)} />
          <View style={styles.sheet}>
            <View style={styles.sheetHeader}>
              <Pressable onPress={() => setOpen(false)} hitSlop={8}>
                <Text style={styles.cancel}>取消</Text>
              </Pressable>
              <Text style={styles.sheetTitle}>
                {mode === 'date' ? '选择日期' : '选择时间'}
              </Text>
              <Pressable
                onPress={() => {
                  onChange(formatValue(draft, mode));
                  setOpen(false);
                }}
                hitSlop={8}
              >
                <Text style={styles.done}>完成</Text>
              </Pressable>
            </View>
            <DateTimePicker
              value={draft}
              mode={mode}
              display={mode === 'date' ? 'inline' : 'spinner'}
              onChange={handleChange}
              locale="zh-CN"
              themeVariant="dark"
              minimumDate={minimumDate}
              maximumDate={maximumDate}
            />
          </View>
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    gap: 6,
  },
  label: {
    color: colors.textSecondary,
    fontSize: 11,
    fontWeight: '600',
  },
  input: {
    minHeight: 44,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    backgroundColor: colors.cardAlt,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.borderStrong,
    borderRadius: radius.sm,
    paddingHorizontal: 12,
  },
  value: {
    color: colors.text,
    fontSize: 14,
    fontWeight: '600',
    fontVariant: ['tabular-nums'],
  },
  placeholder: {
    color: colors.muted,
    fontWeight: '400',
  },
  overlay: {
    flex: 1,
    backgroundColor: colors.overlay,
    justifyContent: 'flex-end',
  },
  backdrop: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
  },
  sheet: {
    backgroundColor: colors.card,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    paddingBottom: 24,
    paddingHorizontal: 12,
  },
  sheetHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 4,
    paddingVertical: 14,
  },
  sheetTitle: {
    color: colors.text,
    fontSize: 15,
    fontWeight: '700',
  },
  cancel: {
    color: colors.textSecondary,
    fontSize: 14,
  },
  done: {
    color: colors.primary,
    fontSize: 14,
    fontWeight: '700',
  },
});
