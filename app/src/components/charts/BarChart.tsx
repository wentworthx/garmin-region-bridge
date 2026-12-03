import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import Svg, { G, Rect, Text as SvgText } from 'react-native-svg';
import { colors } from '../../theme';

export interface BarDatum {
  label: string;
  value: number;
  color?: string;
  highlight?: boolean;
}

interface Props {
  data: BarDatum[];
  height?: number;
  formatValue?: (value: number) => string;
  showValues?: boolean;
  labelEvery?: number;
  color?: string;
  maxValue?: number;
}

export function BarChart({
  data,
  height = 140,
  formatValue = (value) => String(Math.round(value)),
  showValues = false,
  labelEvery = 1,
  color = colors.primary,
  maxValue,
}: Props) {
  const [width, setWidth] = useState(0);

  if (data.length === 0) {
    return (
      <View style={[styles.empty, { height }]}>
        <Text style={styles.emptyText}>暂无数据</Text>
      </View>
    );
  }

  const padding = { left: 6, right: 6, top: showValues ? 20 : 10, bottom: 22 };
  const innerWidth = Math.max(0, width - padding.left - padding.right);
  const innerHeight = Math.max(0, height - padding.top - padding.bottom);
  const max = maxValue ?? Math.max(...data.map((item) => item.value), 0.001);
  const slot = innerWidth / data.length;
  const barWidth = Math.min(30, slot * 0.56);

  return (
    <View
      style={{ height, width: '100%' }}
      onLayout={(event) => setWidth(event.nativeEvent.layout.width)}
    >
      {width > 0 ? (
        <Svg width={width} height={height}>
          {data.map((item, index) => {
            const value = Math.max(0, item.value);
            const barHeight = max > 0 ? (value / max) * innerHeight : 0;
            const x = padding.left + slot * index + (slot - barWidth) / 2;
            const y = padding.top + innerHeight - barHeight;
            const barColor = item.color ?? (item.highlight ? color : colors.borderStrong);
            return (
              <G key={item.label}>
                {barHeight > 0.5 ? (
                  <Rect
                    x={x}
                    y={y}
                    width={barWidth}
                    height={Math.max(3, barHeight)}
                    rx={Math.min(6, barWidth / 2)}
                    fill={barColor}
                  />
                ) : null}
                {showValues ? (
                  <SvgText
                    x={x + barWidth / 2}
                    y={Math.max(11, y - 6)}
                    fill={item.highlight ? colors.text : colors.textSecondary}
                    fontSize={9.5}
                    fontWeight={item.highlight ? '700' : '400'}
                    textAnchor="middle"
                  >
                    {value > 0 ? formatValue(value) : '0'}
                  </SvgText>
                ) : null}
                {index % labelEvery === 0 || index === data.length - 1 ? (
                  <SvgText
                    x={x + barWidth / 2}
                    y={height - 5}
                    fill={item.highlight ? colors.text : colors.muted}
                    fontSize={9.5}
                    textAnchor="middle"
                  >
                    {item.label}
                  </SvgText>
                ) : null}
              </G>
            );
          })}
        </Svg>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  empty: {
    alignItems: 'center',
    justifyContent: 'center',
  },
  emptyText: {
    color: colors.muted,
    fontSize: 12,
  },
});
