import { ThemeId } from "../types/intelligence";

export interface ThemeOption {
  id: ThemeId;
  name: string;
  badge: string;
  swatchBg: string;
  swatchAccent: string;
}

export const THEME_OPTIONS: ThemeOption[] = [
  {
    id: "daylight-archival",
    name: "日光宣纸 · 真源绿",
    badge: "C 经典浅色",
    swatchBg: "#F5F2EB",
    swatchAccent: "#14532D"
  },
  {
    id: "obsidian-cobalt",
    name: "曜石电光 · 证猎蓝",
    badge: "B 经典深色",
    swatchBg: "#09090B",
    swatchAccent: "#2563EB"
  },
  {
    id: "abyssal-emerald",
    name: "深海声呐 · 极光青",
    badge: "暗光护眼",
    swatchBg: "#0B1018",
    swatchAccent: "#10B981"
  },
  {
    id: "nordic-cobalt",
    name: "晨雾岩白 · 皇家蓝",
    badge: "现代清爽",
    swatchBg: "#F3F5F9",
    swatchAccent: "#1D4ED8"
  }
];
