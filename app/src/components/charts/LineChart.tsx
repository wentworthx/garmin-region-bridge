import { useId, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import Svg, {
  Circle,
  Defs,
  G,
  Line,
  LinearGradient,
  Path,
  Stop,
  Text as SvgText,
} from 'react-native-svg';
import { colors } from '../../theme';

export interface LineSeries {
  values: Array<number | null>;
  color: string;
  name?: string;
  fill?: boolean;
}

interface Props {
  series: LineSeries[];
  labels?: string[];
  height?: number;
  min?: number;
  max?: number;
  formatValue?: (value: number) => string;
  showLegend?: boolean;
  compact?: boolean;
}

interface Point {
  x: number;
  y: number;
}

export function LineChart({
  series,
  labels,
  height = 180,
  min,
  max,
  formatValue = (value) => String(Math.round(value)),
  showLegend = true,
  compact = false,
}: Props) {
  const [width, setWidth] = useState(0);
  const rawId = useId();
  const gradientPrefix = `grad${rawId.replace(/[^a-zA-Z0-9]/g, '')}`;

  const allValues = series
    .flatMap((item) => item.values)
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));

  if (allValues.length === 0) {
    return (
      <View style={[styles.empty, { height }]}>
        <Text style={styles.emptyText}>暂无数据</Text>
      </View>
    );
  }

  const padding = compact
    ? { left: 0, right: 2, top: 5, bottom: 2 }
    : { left: 38, right: 12, top: 10, bottom: 22 };
  const innerWidth = Math.max(0, width - padding.left - padding.right);
  const innerHeight = Math.max(0, height - padding.top - padding.bottom);
  const pointCount = Math.max(...series.map((item) => item.values.length), 2);

  let low = min ?? Math.min(...allValues);
  let high = max ?? Math.max(...allValues);
  if (!Number.isFinite(low) || !Number.isFinite(high)) {
    low = 0;
    high = 1;
  }
  if (high === low) {
    const pad = Math.abs(high) * 0.1 || 1;
    low -= pad;
    high += pad;
  } else {
    const pad = (high - low) * 0.08;
    if (min === undefined) low -= pad;
    if (max === undefined) high += pad;
  }

  const xFor = (index: number) => {
    if (pointCount <= 1) return padding.left + innerWidth / 2;
    return padding.left + (index / (pointCount - 1)) * innerWidth;
  };
  const yFor = (value: number) =>
    padding.top + (1 - (value - low) / (high - low)) * innerHeight;
  const bottom = padding.top + innerHeight;

  const segmentsFor = (values: Array<number | null>): Point[][] => {
    const segments: Point[][] = [];
    let current: Point[] = [];
    values.forEach((value, index) => {
      if (value === null || !Number.isFinite(value)) {
        if (current.length > 0) segments.push(current);
        current = [];
        return;
      }
      current.push({ x: xFor(index), y: yFor(value) });
    });
    if (current.length > 0) segments.push(current);
    return segments;
  };

  const labelIndexes: number[] = [];
  if (!compact && labels && labels.length > 0) {
    const count = Math.min(4, labels.length);
    if (count === 1) {
      labelIndexes.push(0);
    } else {
      for (let i = 0; i < count; i += 1) {
        labelIndexes.push(Math.round((i * (labels.length - 1)) / (count - 1)));
      }
    }
  }

  const namedSeries = series.filter((item) => item.name);

  return (
    <View>
      {!compact && showLegend && namedSeries.length > 1 ? (
        <View style={styles.legend}>
          {namedSeries.map((item) => (
            <View key={item.name} style={styles.legendItem}>
              <View style={[styles.legendDot, { backgroundColor: item.color }]} />
              <Text style={styles.legendText}>{item.name}</Text>
            </View>
          ))}
        </View>
      ) : null}
      <View
        style={{ height, width: '100%' }}
        onLayout={(event) => setWidth(event.nativeEvent.layout.width)}
      >
        {width > 0 ? (
          <Svg width={width} height={height}>
            <Defs>
              {series.map((item, index) =>
                item.fill ? (
                  <LinearGradient
                    key={`${item.color}-${index}`}
                    id={`${gradientPrefix}-${index}`}
                    x1="0"
                    y1="0"
                    x2="0"
                    y2="1"
                  >
                    <Stop offset="0" stopColor={item.color} stopOpacity="0.3" />
                    <Stop offset="1" stopColor={item.color} stopOpacity="0" />
                  </LinearGradient>
                ) : null,
              )}
            </Defs>

            {!compact
              ? [0, 0.5, 1].map((fraction) => {
                  const y = padding.top + innerHeight * fraction;
                  const value = high - fraction * (high - low);
                  return (
                    <G key={`grid-${fraction}`}>
                      <Line
                        x1={padding.left}
                        y1={y}
                        x2={padding.left + innerWidth}
                        y2={y}
                        stroke={colors.border}
                        strokeWidth={0.7}
                        strokeDasharray="3 6"
                      />
                      <SvgText
                        x={padding.left - 8}
                        y={y + 3}
                        fill={colors.muted}
                        fontSize={9.5}
                        textAnchor="end"
                      >
                        {formatValue(value)}
                      </SvgText>
                    </G>
                  );
                })
              : null}

            {series.map((item, seriesIndex) => {
              const segments = segmentsFor(item.values);
              return segments.map((segment, segmentIndex) => {
                if (segment.length === 0) return null;
                const linePath = segment
                  .map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x} ${point.y}`)
                  .join(' ');
                const first = segment[0];
                const last = segment[segment.length - 1];
                const fillPath = `${linePath} L ${last.x} ${bottom} L ${first.x} ${bottom} Z`;
                return (
                  <G key={`${seriesIndex}-${segmentIndex}`}>
                    {item.fill ? (
                      <Path
                        d={fillPath}
                        fill={`url(#${gradientPrefix}-${seriesIndex})`}
                      />
                    ) : null}
                    <Path
                      d={linePath}
                      fill="none"
                      stroke={item.color}
                      strokeWidth={compact ? 1.8 : 2.2}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    {!compact ? (
                      <Circle
                        cx={last.x}
                        cy={last.y}
                        r={3.2}
                        fill={colors.card}
                        stroke={item.color}
                        strokeWidth={2}
                      />
                    ) : null}
                  </G>
                );
              });
            })}

            {labelIndexes.map((index, position) => (
              <SvgText
                key={`label-${index}-${position}`}
                x={xFor(index)}
                y={height - 6}
                fill={colors.muted}
                fontSize={9.5}
                textAnchor={
                  position === 0 ? 'start' : position === labelIndexes.length - 1 ? 'end' : 'middle'
                }
              >
                {labels?.[index] ?? ''}
              </SvgText>
            ))}
          </Svg>
        ) : null}
      </View>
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
  legend: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 14,
    marginBottom: 8,
  },
  legendItem: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  legendDot: {
    width: 7,
    height: 7,
    borderRadius: 4,
  },
  legendText: {
    color: colors.textSecondary,
    fontSize: 11,
  },
});
