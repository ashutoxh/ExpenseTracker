import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "");
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return [r, g, b];
}

function relLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(fgHex: string, bgHex: string): number {
  const l1 = relLuminance(fgHex);
  const l2 = relLuminance(bgHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function parseTokensInBlock(blockBody: string): Record<string, string> {
  const out: Record<string, string> = {};
  const re = /--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;/g;
  for (const m of blockBody.matchAll(re)) {
    const name = m[1];
    const val = m[2];
    if (name && val) out[name] = val.toLowerCase();
  }
  return out;
}

function extractThemeBlock(css: string, selectorStart: string): Record<string, string> {
  const idx = css.indexOf(selectorStart);
  if (idx === -1) throw new Error(`Missing theme block starting with ${selectorStart}`);
  const openBrace = css.indexOf("{", idx);
  const closeBrace = css.indexOf("}", openBrace);
  if (openBrace === -1 || closeBrace === -1) {
    throw new Error(`Malformed theme block for ${selectorStart}`);
  }
  return parseTokensInBlock(css.slice(openBrace + 1, closeBrace));
}

function collectTsxFiles(dir: string): string[] {
  const files: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...collectTsxFiles(full));
    } else if (entry.name.endsWith(".tsx")) {
      files.push(full);
    }
  }
  return files;
}

function reqToken(tokens: Record<string, string>, key: string): string {
  const val = tokens[key];
  if (!val) throw new Error(`Missing CSS token --${key}`);
  return val;
}

describe("Expense Tracker dark & light theme tokens and contrast", () => {
  const tokensPath = path.resolve(__dirname, "../src/styles/tokens.css");
  const css = fs.readFileSync(tokensPath, "utf-8");
  const themes: Array<{ name: string; tokens: Record<string, string> }> = [
    { name: "dark (default)", tokens: extractThemeBlock(css, ':root[data-theme="dark"]') },
    { name: "light", tokens: extractThemeBlock(css, ':root[data-theme="light"]') },
  ];

  for (const { name, tokens: t } of themes) {
    it(`${name}: meets >= 4.5:1 WCAG AA contrast for every text/surface pair`, () => {
      const bg = reqToken(t, "bg");
      const surface = reqToken(t, "surface");
      const card = reqToken(t, "card");
      const raised = reqToken(t, "raised");
      const text = reqToken(t, "text");
      const textMuted = reqToken(t, "text-muted");
      const accent = reqToken(t, "accent");
      const accentText = reqToken(t, "accent-text");
      const accentSoft = reqToken(t, "accent-soft");
      const link = reqToken(t, "link");

      for (const surf of [bg, surface, card, raised]) {
        expect(contrastRatio(text, surf)).toBeGreaterThanOrEqual(4.5);
        expect(contrastRatio(textMuted, surf)).toBeGreaterThanOrEqual(4.5);
      }

      expect(contrastRatio(accentText, accent)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(text, accentSoft)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(link, bg)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(link, card)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(reqToken(t, "good"), card)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(reqToken(t, "warn"), card)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(reqToken(t, "bad"), card)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(reqToken(t, "good"), bg)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(reqToken(t, "warn"), bg)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(reqToken(t, "bad"), bg)).toBeGreaterThanOrEqual(4.5);
    });

    it(`${name}: meets >= 3.0:1 non-text contrast for chart palette on bg and card`, () => {
      const bg = reqToken(t, "bg");
      const card = reqToken(t, "card");
      for (const key of ["chart-1", "chart-2", "chart-3", "chart-4", "chart-5", "chart-other"]) {
        expect(contrastRatio(reqToken(t, key), bg)).toBeGreaterThanOrEqual(3.0);
        expect(contrastRatio(reqToken(t, key), card)).toBeGreaterThanOrEqual(3.0);
      }
    });
  }

  it("keeps Graphite spending bars and budget segments visible against their tracks", () => {
    const tokens = extractThemeBlock(css, ':root[data-theme="dark"]');
    const track = reqToken(tokens, "track");
    const groups = Object.keys(tokens).filter((key) => key.startsWith("group-"));
    expect(groups.length).toBeGreaterThan(0);
    for (const key of [...groups, "chart-1", "reserved"]) {
      expect(contrastRatio(reqToken(tokens, key), track), key).toBeGreaterThanOrEqual(3);
    }
    expect(
      contrastRatio(reqToken(tokens, "accent"), reqToken(tokens, "accent-soft")),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it("contains zero raw hex color literals inside React TSX components", () => {
    const tsxFiles = collectTsxFiles(path.resolve(__dirname, "../src"));
    expect(tsxFiles.length).toBeGreaterThan(0);
    const hexRegex = /#[0-9a-fA-F]{3,8}\b/;
    for (const f of tsxFiles) {
      const content = fs.readFileSync(f, "utf-8");
      expect(content, `Raw hex color found in ${f}`).not.toMatch(hexRegex);
    }
  });
});
