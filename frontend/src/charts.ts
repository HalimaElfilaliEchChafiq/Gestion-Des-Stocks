import { BarChart, LineChart } from "echarts/charts";
import {
  AriaComponent,
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  MarkPointComponent,
  TooltipComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import type { EChartsCoreOption } from "echarts/core";
import { SVGRenderer } from "echarts/renderers";

echarts.use([
  AriaComponent,
  BarChart,
  GridComponent,
  LegendComponent,
  LineChart,
  MarkAreaComponent,
  MarkLineComponent,
  MarkPointComponent,
  SVGRenderer,
  TooltipComponent,
]);

interface ActivityData {
  days: string[];
  received: number[];
  left: number[];
}
interface ForecastData {
  past_days: string[];
  past: number[];
  days: string[];
  mean: number[];
  low: number[];
  high: number[];
  stock: number[];
  past_stock: number[];
  reorder_point: number;
  on_hand: number;
  today: string;
  lead_days: number;
  stockout_on: string | null;
  order_by: string | null;
  band: string;
}

function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(`--color-${name}`).trim();
}

const dayFormat = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });
const longFormat = new Intl.DateTimeFormat("en-GB", {
  weekday: "short",
  day: "numeric",
  month: "short",
  year: "numeric",
});
const shortDay = (iso: string): string => dayFormat.format(new Date(`${iso}T12:00`));
const longDay = (iso: string): string => longFormat.format(new Date(`${iso}T12:00`));
const number = (value: number): string =>
  value.toLocaleString("en-GB", { maximumFractionDigits: value < 10 ? 1 : 0 });

function base(): EChartsCoreOption {
  return {
    animation: false,
    aria: { enabled: true },
    textStyle: { fontFamily: token("font") || "IBM Plex Sans Variable, sans-serif", fontSize: 12 },
    tooltip: {
      trigger: "axis",
      backgroundColor: token("side"),
      borderWidth: 0,
      padding: [8, 12],
      textStyle: { color: token("side-ink"), fontSize: 13 },
      axisPointer: { lineStyle: { color: token("line-strong") } },
    },
  };
}

function dayAxis(days: string[]): Record<string, unknown> {
  return {
    type: "category",
    data: days,
    boundaryGap: true,
    axisTick: { show: false },
    axisLine: { lineStyle: { color: token("line-strong") } },
    axisLabel: dayLabels(),
  };
}

function dayLabels(): Record<string, unknown> {
  return { color: token("ink-3"), formatter: shortDay, hideOverlap: true };
}

function valueAxis(name: string): Record<string, unknown> {
  return {
    type: "value",
    name,
    nameTextStyle: { color: token("ink-3"), align: "left" },
    nameGap: 12,
    splitNumber: 4,
    minInterval: 1,
    axisLabel: { color: token("ink-3") },
    splitLine: { lineStyle: { color: token("line") } },
  };
}

function legend(extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    top: 0,
    right: 0,
    icon: "roundRect",
    itemWidth: 14,
    itemHeight: 4,
    itemGap: 18,
    textStyle: { color: token("ink-2"), fontSize: 13 },
    ...extra,
  };
}

function activity(data: ActivityData): EChartsCoreOption {
  return {
    ...base(),
    grid: { left: 44, right: 8, top: 40, bottom: 26 },
    legend: legend(),
    xAxis: { ...dayAxis(data.days), axisLabel: { ...dayLabels(), margin: 10 }, position: "bottom" },
    yAxis: {
      ...valueAxis("pieces per day, in above and out below"),
      axisLabel: { color: token("ink-3"), formatter: (value: number) => number(Math.abs(value)) },
    },
    tooltip: {
      ...(base()["tooltip"] as object),
      formatter: (points: { dataIndex: number; seriesName: string; value: number }[]) =>
        [longDay(data.days[points[0]?.dataIndex ?? 0] ?? "")]
          .concat(points.map((p) => `${p.seriesName}: ${number(Math.abs(p.value))}`))
          .join("<br>"),
    },
    series: [
      {
        name: "Received",
        type: "bar",
        stack: "flow",
        data: data.received,
        barMaxWidth: 9,
        itemStyle: { color: token("info") },
      },
      {
        name: "Sold and used",
        type: "bar",
        stack: "flow",
        data: data.left.map((pieces) => -pieces),
        barMaxWidth: 9,
        itemStyle: { color: token("ink-3") },
      },
    ],
  };
}

function addDays(iso: string, count: number): string {
  const day = new Date(`${iso}T12:00Z`);
  day.setUTCDate(day.getUTCDate() + count);
  return day.toISOString().slice(0, 10);
}

function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(to) - Date.parse(from)) / 86_400_000);
}

/** A short delivery leaves no room for the word, which the advice next to the chart explains. */
function deliveryName(days: number): string {
  return days > ROOM_FOR_LABEL ? `Delivery\n${days} days` : `${days} d`;
}

/** Fewer days than this leave no room for the words inside the coloured span. */
const ROOM_FOR_LABEL = 8;

/** Demand above, stock below, one time axis: when does the shelf run empty? */
function forecast(data: ForecastData): EChartsCoreOption {
  const days = [...data.past_days, ...data.days];
  const gap = data.past_days.map(() => null);
  const after = data.days.map(() => null);
  const arrival = addDays(data.today, data.lead_days);
  const danger = token("danger");
  const label = (text: string, color: string, position = "insideEndTop") => ({
    formatter: text,
    color,
    fontSize: 13,
    fontWeight: 600,
    position,
    rotate: 0,
  });
  const lines: Record<string, unknown>[] = [
    {
      xAxis: data.today,
      lineStyle: { color: token("ink-3"), type: "solid", width: 1 },
      label: { ...label("Today", token("ink-2"), "end"), distance: 4, align: "right" },
    },
  ];
  if (data.stockout_on && days.includes(data.stockout_on)) {
    lines.push({
      xAxis: data.stockout_on,
      lineStyle: { color: danger, type: "solid", width: 1.5 },
      label: {
        ...label(`Empty on ${shortDay(data.stockout_on)}`, danger, "end"),
        distance: 4,
        align: "left",
      },
    });
  }
  lines.push({
    yAxis: data.reorder_point,
    lineStyle: { color: token("ink-3"), type: "dashed", width: 1 },
    label: {
      ...label(`Reorder point ${number(data.reorder_point)}`, token("ink-2"), "insideEndTop"),
      fontWeight: 500,
    },
  });
  const spans: Record<string, unknown>[][] = [
    [{ xAxis: data.today, name: deliveryName(data.lead_days) }, { xAxis: arrival }],
  ];
  const spare = data.stockout_on ? daysBetween(arrival, data.stockout_on) : 0;
  if (data.stockout_on && spare >= ROOM_FOR_LABEL && days.includes(data.stockout_on)) {
    spans.push([
      {
        xAxis: arrival,
        name: "Safety\nmargin",
        itemStyle: { color: token("ochre"), opacity: 0.16 },
        label: { color: token("warning") },
      },
      { xAxis: data.stockout_on },
    ]);
  }
  return {
    ...base(),
    legend: legend({ data: ["Past demand", "Forecast", "Stock on the shelf"] }),
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: [
      { left: 44, right: 14, top: 44, height: "44%" },
      { left: 44, right: 14, bottom: 26, height: "25%" },
    ],
    xAxis: [
      { ...dayAxis(days), axisLabel: { show: false } },
      { ...dayAxis(days), gridIndex: 1 },
    ],
    yAxis: [
      valueAxis("demand, pieces per day"),
      { ...valueAxis("stock, pieces"), gridIndex: 1, splitNumber: 2 },
    ],
    tooltip: {
      ...(base()["tooltip"] as object),
      formatter: (points: { dataIndex: number }[]) => {
        const index = points[0]?.dataIndex ?? 0;
        const ahead = index - data.past.length;
        const title = longDay(days[index] ?? "");
        if (ahead < 0) {
          return [
            title,
            `Demand: ${number(data.past[index] ?? 0)}`,
            `Stock in the evening: ${number(data.past_stock[index] ?? 0)}`,
          ].join("<br>");
        }
        const low = number(data.low[ahead] ?? 0);
        const high = number(data.high[ahead] ?? 0);
        return [
          title,
          `Forecast: ${number(data.mean[ahead] ?? 0)} (${data.band} band ${low} to ${high})`,
          `Expected stock in the evening: ${number(data.stock[ahead] ?? 0)}`,
        ].join("<br>");
      },
    },
    series: [
      {
        name: "Past demand",
        type: "bar",
        data: [...data.past, ...after],
        barMaxWidth: 7,
        itemStyle: { color: token("ink-3") },
      },
      {
        name: "low",
        type: "line",
        stack: "band",
        data: [...gap, ...data.low],
        symbol: "none",
        lineStyle: { opacity: 0 },
      },
      {
        name: "band",
        type: "line",
        stack: "band",
        data: [...gap, ...data.high.map((high, i) => high - (data.low[i] ?? 0))],
        symbol: "none",
        lineStyle: { opacity: 0 },
        areaStyle: { color: token("accent"), opacity: 0.16 },
      },
      {
        name: "Forecast",
        type: "line",
        data: [...gap, ...data.mean],
        symbol: "none",
        lineStyle: { color: token("accent"), width: 2 },
        itemStyle: { color: token("accent") },
      },
      {
        name: "Stock on the shelf",
        type: "line",
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: [...data.past_stock, ...data.stock],
        symbol: "none",
        lineStyle: { color: token("ochre"), width: 2 },
        itemStyle: { color: token("ochre") },
        areaStyle: { color: token("ochre"), opacity: 0.1 },
        markLine: { symbol: "none", silent: true, animation: false, data: lines },
        markArea: {
          silent: true,
          itemStyle: { color: token("info"), opacity: 0.1 },
          label: {
            color: token("info"),
            textBorderColor: token("paper"),
            textBorderWidth: 3,
            fontSize: 13,
            fontWeight: 600,
            position: "insideTop",
            lineHeight: 16,
          },
          data: spans,
        },
      },
    ],
  };
}

const builders = {
  activity: (data: unknown) => activity(data as ActivityData),
  forecast: (data: unknown) => forecast(data as ForecastData),
};

export function draw(element: HTMLElement): void {
  const kind = element.dataset["chart"] as keyof typeof builders;
  const source = document.querySelector(`#${element.dataset["source"] ?? ""}`);
  if (!source?.textContent || echarts.getInstanceByDom(element)) return;
  const chart = echarts.init(element, null, { renderer: "svg" });
  chart.setOption(builders[kind](JSON.parse(source.textContent)));
  new ResizeObserver(() => {
    chart.resize();
  }).observe(element);
}
