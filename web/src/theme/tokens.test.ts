/// <reference types="node" />
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

type Rgb = [number, number, number];
type Matrix = [Rgb, Rgb, Rgb];

const css = readFileSync("src/index.css", "utf8");
const ASSETS = ["equity", "fixed-income", "commodity", "crypto", "options", "cash", "other"];

/** The hex variables declared in one top-level rule of index.css. */
function tokens(selector: string): Record<string, string> {
  const body = css.split(`\n${selector} {`)[1]?.split("\n}")[0] ?? "";
  return Object.fromEntries(
    [...body.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6});/g)].map((m) => [m[1], m[2]]),
  );
}

const light = tokens(":root");
const themes = { light, dark: { ...light, ...tokens('[data-theme="dark"]') } };

function linear(hex: string | undefined): Rgb {
  if (!hex) throw new Error("Token missing from index.css");
  const channel = (i: number) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return [channel(1), channel(3), channel(5)];
}

const dot = (a: Rgb, b: Rgb) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const apply = (m: Matrix, v: Rgb): Rgb => [dot(m[0], v), dot(m[1], v), dot(m[2], v)];

/** WCAG 2.1 contrast ratio. */
function contrast(a: string | undefined, b: string | undefined) {
  const [x, y] = [a, b].map((hex) => dot([0.2126, 0.7152, 0.0722], linear(hex)) + 0.05);
  return Math.max(x ?? 0, y ?? 0) / Math.min(x ?? 0, y ?? 0);
}

const IDENTITY: Matrix = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
/** Full-strength colour-blindness simulation (Machado et al. 2009), on linear RGB. */
const PROTAN: Matrix = [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]];
const DEUTAN: Matrix = [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]];
/** Linear RGB to OKLab, in two steps. */
const TO_LMS: Matrix = [[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566], [0.0883024619, 0.2817188376, 0.6299787005]];
const TO_LAB: Matrix = [[0.2104542553, 0.793617785, -0.0040720468], [1.9779984951, -2.428592205, 0.4505937099], [0.0259040371, 0.7827717662, -0.808675766]];

function oklab(rgb: Rgb): Rgb {
  const clamped = rgb.map((c) => Math.min(1, Math.max(0, c))) as Rgb;
  return apply(TO_LAB, apply(TO_LMS, clamped).map(Math.cbrt) as Rgb);
}

describe.each(Object.entries(themes))("%s theme", (_, theme) => {
  it.each(ASSETS)("%s reaches 3:1 on the page and card backgrounds", (asset) => {
    expect(contrast(theme[`asset-${asset}`], theme.page)).toBeGreaterThanOrEqual(3);
    expect(contrast(theme[`asset-${asset}`], theme.surface)).toBeGreaterThanOrEqual(3);
  });

  it("keeps text at 4.5:1", () => {
    for (const ink of ["ink", "ink-muted", "accent"]) {
      expect(contrast(theme[ink], theme.page)).toBeGreaterThanOrEqual(4.5);
      expect(contrast(theme[ink], theme.surface)).toBeGreaterThanOrEqual(4.5);
    }
    expect(contrast(theme["accent-ink"], theme.accent)).toBeGreaterThanOrEqual(4.5);
  });
});

describe("asset-class palette", () => {
  it("has the same colour for each class in both themes", () => {
    const names = Object.keys(light).filter((name) => name.startsWith("asset-"));
    expect(names).toEqual(ASSETS.map((asset) => `asset-${asset}`));
    expect(css.match(/--asset-[\w-]+:/g)).toHaveLength(ASSETS.length);
  });

  it.each([
    ["normal", IDENTITY, 15],
    ["protan", PROTAN, 8],
    ["deutan", DEUTAN, 8],
  ] as [string, Matrix, number][])("keeps every pair apart in %s vision", (_, matrix, min) => {
    const labs = ASSETS.map((a) => oklab(apply(matrix, linear(light[`asset-${a}`]))));
    labs.forEach((a, i) => {
      labs.slice(i + 1).forEach((b) => {
        expect(100 * Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])).toBeGreaterThan(min);
      });
    });
  });
});
