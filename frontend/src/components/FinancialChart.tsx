import React, { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([BarChart, LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer]);

function readThemePalette(dark: boolean) {
  return dark
    ? {
        ink: "#eef3f5",
        muted: "#8ea1ac",
        grid: "rgba(142, 161, 172, 0.14)",
        track: "rgba(255, 255, 255, 0.05)",
        surface: "#121b22",
        border: "#2f434f",
        series: ["#63d5b7", "#6ea8ff", "#e4b563", "#94a3b8", "#3fd8a2"],
        positive: ["#146657", "#63d5b7"] as [string, string],
        sapphire: ["#1d4ed8", "#6ea8ff"] as [string, string],
        negative: ["#dc2626", "#f87171"] as [string, string],
        warning: ["#b45309", "#f4be5e"] as [string, string],
      }
    : {
        ink: "#0b1419",
        muted: "#50626c",
        grid: "rgba(11, 20, 25, 0.08)",
        track: "rgba(11, 20, 25, 0.045)",
        surface: "#ffffff",
        border: "#c2ccc6",
        series: ["#0d1c22", "#145c4f", "#1d4ed8", "#8d5c16", "#0f766e"],
        positive: ["#0d5a48", "#1a8a6e"] as [string, string],
        sapphire: ["#0d1c22", "#1e4b8f"] as [string, string],
        negative: ["#991b1b", "#dc2626"] as [string, string],
        warning: ["#8d4d0e", "#c98520"] as [string, string],
      };
}

function hGrad(pair: [string, string]) {
  return new echarts.graphic.LinearGradient(0, 0, 1, 0, [
    { offset: 0, color: pair[0] },
    { offset: 1, color: pair[1] },
  ]);
}

function vAreaGrad(hex: string) {
  return new echarts.graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: `${hex}2c` },
    { offset: 1, color: `${hex}00` },
  ]);
}

export function EChartBox({
  option,
  height = 240,
  ariaLabel,
  onBarClick,
}: {
  option: echarts.EChartsCoreOption;
  height?: number;
  ariaLabel: string;
  onBarClick?: (dataIndex: number) => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const chart = echarts.init(el, undefined, { renderer: "canvas" });
    chart.setOption(option);

    if (onBarClick) {
      chart.on("click", (params: { dataIndex?: number }) => {
        if (typeof params.dataIndex === "number") onBarClick(params.dataIndex);
      });
    }

    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(el);
    return () => {
      ro.disconnect();
      chart.dispose();
    };
  }, [option, onBarClick]);

  return (
    <div
      ref={ref}
      role="img"
      aria-label={ariaLabel}
      style={{ height: `${height}px`, width: "100%" }}
    />
  );
}

export function HorizontalComparisonChart({
  title,
  unit,
  items,
  dark,
  onSelect,
}: {
  title: string;
  unit?: string;
  items: { label: string; value: number; display: string; tone?: "default" | "positive" | "warning" | "negative" }[];
  dark: boolean;
  onSelect?: (index: number) => void;
}) {
  const pal = readThemePalette(dark);
  const option: echarts.EChartsCoreOption = {
    animationDuration: 440,
    animationEasing: "cubicOut",
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow", shadowStyle: { color: pal.track } },
      backgroundColor: pal.surface,
      borderColor: pal.border,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: pal.ink, fontSize: 12, fontFamily: "Inter, Segoe UI, sans-serif" },
      extraCssText: "border-radius: 8px; box-shadow: 0 12px 28px -8px rgba(9, 14, 26, 0.28);",
      formatter: (params: any) => {
        const p = Array.isArray(params) ? params[0] : params;
        const item = items[p?.dataIndex ?? 0];
        return item
          ? `<div style="font-weight:600;margin-bottom:2px">${item.label}</div><div style="font-family:IBM Plex Mono,Consolas,monospace;font-weight:700">${item.display}</div>`
          : "";
      },
    },
    grid: { left: 14, right: 112, top: 10, bottom: 14, containLabel: true },
    xAxis: {
      type: "value",
      splitLine: { lineStyle: { color: pal.grid, type: "dashed" } },
      axisLabel: { color: pal.muted, fontSize: 11, fontFamily: "IBM Plex Mono, Consolas, monospace" },
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: items.map((i) => i.label),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: pal.ink, fontSize: 12, fontWeight: 600 },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 24,
        showBackground: true,
        backgroundStyle: { color: pal.track, borderRadius: [0, 6, 6, 0] },
        data: items.map((item, idx) => ({
          value: item.value,
          itemStyle: {
            borderRadius: [0, 6, 6, 0],
            color:
              item.value < 0
                ? hGrad(pal.negative)
                : item.tone === "positive"
                  ? hGrad(pal.positive)
                  : item.tone === "warning"
                    ? hGrad(pal.warning)
                    : idx === 0
                      ? hGrad(pal.sapphire)
                      : idx === 1
                        ? hGrad(pal.positive)
                        : pal.series[idx % pal.series.length],
          },
          label: {
            show: true,
            position: "right",
            distance: 8,
            formatter: () => item.display,
            color: pal.ink,
            fontSize: 12,
            fontWeight: 700,
            fontFamily: "IBM Plex Mono, Consolas, monospace",
          },
        })),
      },
    ],
  };

  return (
    <div className="rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-surface)] p-4">
      <div className="flex items-center justify-between gap-2 mb-2">
        <span className="text-sm font-semibold text-[var(--ink-primary)]">{title}</span>
        {unit && <span className="text-xs font-mono-code text-[var(--ink-muted)]">{unit}</span>}
      </div>
      <EChartBox
        option={option}
        height={Math.max(135, items.length * 42 + 24)}
        ariaLabel={title}
        onBarClick={onSelect}
      />
    </div>
  );
}

export function BenchmarkBarChart({
  items,
  dark,
}: {
  items: { label: string; num: number; den: number; tone?: "positive" | "warning" | "default" }[];
  dark: boolean;
}) {
  const pal = readThemePalette(dark);
  const option: echarts.EChartsCoreOption = {
    animationDuration: 480,
    animationEasing: "cubicOut",
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow", shadowStyle: { color: pal.track } },
      backgroundColor: pal.surface,
      borderColor: pal.border,
      borderWidth: 1,
      padding: [9, 13],
      textStyle: { color: pal.ink, fontSize: 12, fontFamily: "Inter, Segoe UI, sans-serif" },
      extraCssText: "border-radius: 8px; box-shadow: 0 12px 28px -8px rgba(9, 14, 26, 0.28);",
      formatter: (params: any) => {
        const p = Array.isArray(params) ? params[0] : params;
        const item = items[p?.dataIndex ?? 0];
        if (!item) return "";
        const pct = item.den > 0 ? ((item.num / item.den) * 100).toFixed(1) : "0.0";
        return `<div style="font-weight:600;margin-bottom:3px">${item.label}</div><div style="font-family:IBM Plex Mono,Consolas,monospace;font-weight:700">${item.num} / ${item.den} (${pct}%)</div>`;
      },
    },
    grid: { left: 18, right: 138, top: 10, bottom: 24, containLabel: true },
    xAxis: {
      type: "value",
      min: 0,
      max: 100,
      splitLine: { lineStyle: { color: pal.grid, type: "dashed" } },
      axisLabel: { color: pal.muted, fontSize: 11, fontFamily: "IBM Plex Mono, Consolas, monospace", formatter: "{value}%" },
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: items.map((i) => i.label),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: pal.ink, fontSize: 12.5, fontWeight: 600 },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 22,
        showBackground: true,
        backgroundStyle: { color: pal.track, borderRadius: [0, 6, 6, 0] },
        data: items.map((item) => {
          const pct = item.den > 0 ? Number(((item.num / item.den) * 100).toFixed(2)) : 0;
          return {
            value: pct,
            itemStyle: {
              borderRadius: [0, 6, 6, 0],
              color:
                item.tone === "warning" || pct < 50
                  ? hGrad(pal.warning)
                  : item.tone === "positive" || pct >= 90
                    ? hGrad(pal.positive)
                    : hGrad(pal.sapphire),
            },
            label: {
              show: true,
              position: "right",
              distance: 10,
              formatter: () => `${item.num}/${item.den} (${pct.toFixed(1)}%)`,
              color: pal.ink,
              fontSize: 12,
              fontWeight: 700,
              fontFamily: "IBM Plex Mono, Consolas, monospace",
            },
          };
        }),
      },
    ],
  };

  return (
    <EChartBox
      option={option}
      height={Math.max(168, items.length * 52 + 34)}
      ariaLabel="Benchmark dataset comparison chart"
    />
  );
}

export function PeerTrendEChart({
  title,
  periods,
  series,
  median,
  unitSuffix,
  dark,
}: {
  title: string;
  periods: string[];
  series: { name: string; values: (number | null)[] }[];
  median?: (number | null)[];
  unitSuffix: string;
  dark: boolean;
}) {
  const pal = readThemePalette(dark);
  const ecSeries: any[] = series.map((s, idx) => {
    const color = pal.series[idx % pal.series.length];
    return {
      name: s.name,
      type: "line",
      connectNulls: false,
      smooth: 0.18,
      symbol: "circle",
      symbolSize: 7,
      lineStyle: { width: 2.4, color },
      itemStyle: { color, borderColor: pal.surface, borderWidth: 1.5 },
      areaStyle: idx === 0 ? { color: vAreaGrad(color) } : undefined,
      data: s.values,
    };
  });
  if (median && median.some((v) => v !== null)) {
    ecSeries.push({
      name: "Peer median",
      type: "line",
      connectNulls: false,
      symbol: "none",
      lineStyle: { width: 1.6, type: "dashed", color: pal.muted },
      data: median,
    });
  }
  const option: echarts.EChartsCoreOption = {
    animationDuration: 460,
    animationEasing: "cubicOut",
    tooltip: {
      trigger: "axis",
      backgroundColor: pal.surface,
      borderColor: pal.border,
      borderWidth: 1,
      padding: [9, 12],
      textStyle: { color: pal.ink, fontSize: 12, fontFamily: "Inter, Segoe UI, sans-serif" },
      extraCssText: "border-radius: 8px; box-shadow: 0 12px 28px -8px rgba(9, 14, 26, 0.28);",
    },
    legend: { bottom: 0, icon: "roundRect", itemWidth: 12, itemHeight: 4, textStyle: { color: pal.muted, fontSize: 11.5 } },
    grid: { left: 16, right: 18, top: 16, bottom: 38, containLabel: true },
    xAxis: {
      type: "category",
      data: periods,
      axisLabel: { color: pal.muted, fontSize: 11, fontFamily: "IBM Plex Mono, Consolas, monospace" },
      axisLine: { lineStyle: { color: pal.grid } },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      splitLine: { lineStyle: { color: pal.grid, type: "dashed" } },
      axisLabel: { color: pal.muted, fontSize: 11, fontFamily: "IBM Plex Mono, Consolas, monospace", formatter: `{value}${unitSuffix}` },
    },
    series: ecSeries,
  };

  return (
    <div className="rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-surface)] p-4">
      <div className="flex items-center justify-between gap-2 mb-2">
        <div className="text-sm font-semibold text-[var(--ink-primary)]">{title}</div>
        <span className="text-[11px] font-mono-code text-[var(--ink-muted)]">{unitSuffix || "Units"}</span>
      </div>
      <EChartBox option={option} height={232} ariaLabel={title} />
    </div>
  );
}

export function GroupedMetricChart({
  categories,
  series,
  dark,
  ariaLabel,
  unitSuffix = "%",
  max,
  horizontal = false,
  height = 260,
}: {
  categories: string[];
  series: { name: string; values: number[]; tone?: "positive" | "sapphire" | "warning" | "muted" }[];
  dark: boolean;
  ariaLabel: string;
  unitSuffix?: string;
  max?: number;
  horizontal?: boolean;
  height?: number;
}) {
  const pal = readThemePalette(dark);
  const pickColor = (tone: "positive" | "sapphire" | "warning" | "muted" | undefined, idx: number) => {
    if (tone === "positive") return horizontal ? hGrad(pal.positive) : pal.positive[1];
    if (tone === "sapphire") return horizontal ? hGrad(pal.sapphire) : pal.sapphire[1];
    if (tone === "warning") return horizontal ? hGrad(pal.warning) : pal.warning[1];
    if (tone === "muted") return pal.muted;
    return pal.series[idx % pal.series.length];
  };

  const valueAxis = {
    type: "value" as const,
    min: 0,
    ...(typeof max === "number" ? { max } : {}),
    splitLine: { lineStyle: { color: pal.grid, type: "dashed" as const } },
    axisLabel: {
      color: pal.muted,
      fontSize: 11,
      fontFamily: "IBM Plex Mono, Consolas, monospace",
      formatter: `{value}${unitSuffix}`,
    },
  };

  const categoryAxis = {
    type: "category" as const,
    inverse: horizontal,
    data: categories,
    axisLine: { lineStyle: { color: pal.grid } },
    axisTick: { show: false },
    axisLabel: {
      color: pal.ink,
      fontSize: 11.5,
      fontWeight: 600,
    },
  };

  const option: echarts.EChartsCoreOption = {
    animationDuration: 460,
    animationEasing: "cubicOut",
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow", shadowStyle: { color: pal.track } },
      backgroundColor: pal.surface,
      borderColor: pal.border,
      borderWidth: 1,
      padding: [9, 13],
      textStyle: { color: pal.ink, fontSize: 12, fontFamily: "Inter, Segoe UI, sans-serif" },
      extraCssText: "border-radius: 8px; box-shadow: 0 12px 28px -8px rgba(9, 14, 26, 0.28);",
      formatter: (params: any) => {
        const list = Array.isArray(params) ? params : [params];
        const title = list[0]?.axisValueLabel || "";
        const rows = list
          .map(
            (p: any) =>
              `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:3px"><span>${p.marker}${p.seriesName}</span><span style="font-family:IBM Plex Mono,Consolas,monospace;font-weight:700">${Number(p.value).toFixed(unitSuffix.includes("ms") ? 2 : 1)}${unitSuffix}</span></div>`,
          )
          .join("");
        return `<div style="font-weight:600;margin-bottom:4px">${title}</div>${rows}`;
      },
    },
    legend: {
      top: 0,
      right: 4,
      icon: "roundRect",
      itemWidth: 10,
      itemHeight: 8,
      textStyle: { color: pal.muted, fontSize: 11.5 },
    },
    grid: {
      left: horizontal ? 14 : 14,
      right: horizontal ? 56 : 16,
      top: 34,
      bottom: 18,
      containLabel: true,
    },
    xAxis: horizontal ? valueAxis : categoryAxis,
    yAxis: horizontal ? categoryAxis : valueAxis,
    series: series.map((s, idx) => ({
      name: s.name,
      type: "bar",
      barMaxWidth: horizontal ? 13 : 22,
      barGap: "18%",
      itemStyle: {
        color: pickColor(s.tone, idx),
        borderRadius: horizontal ? [0, 5, 5, 0] : [5, 5, 0, 0],
      },
      label: {
        show: !horizontal || series.length <= 2,
        position: horizontal ? "right" : "top",
        distance: 5,
        color: pal.muted,
        fontSize: 10.5,
        fontWeight: 600,
        fontFamily: "IBM Plex Mono, Consolas, monospace",
        formatter: (p: any) => `${Number(p.value).toFixed(unitSuffix.includes("ms") ? 1 : 1)}${unitSuffix === "%" ? "%" : ""}`,
      },
      data: s.values,
    })),
  };

  return <EChartBox option={option} height={height} ariaLabel={ariaLabel} />;
}
