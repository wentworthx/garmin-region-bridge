import type { StyleProp, ViewStyle } from 'react-native';

export interface DateTimeFieldProps {
  label?: string;
  value: string;
  onChange: (value: string) => void;
  mode: 'date' | 'time';
  placeholder?: string;
  minimumDate?: Date;
  maximumDate?: Date;
  style?: StyleProp<ViewStyle>;
}
