// Builds the static files of the application into src/inventory/static/app.
import { execFileSync } from "node:child_process";
import { cp, mkdir, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import esbuild from "esbuild";

const here = path.dirname(fileURLToPath(import.meta.url));
const out = path.join(here, "../src/inventory/static/app");
const templates = path.join(here, "../src/inventory/templates");
const watch = process.argv.includes("--watch");
const require = createRequire(import.meta.url);

/** Names after `icon` tags in the templates and in the Python code, so that only used icons ship. */
async function usedIcons() {
  const names = new Set(["box"]);
  const folders = [templates, path.join(here, "../src/inventory"), path.join(here, "src")];
  for (const folder of folders) {
    for (const file of await readdir(folder, { recursive: true })) {
      if (!/\.(html|py|ts)$/.test(file)) continue;
      const text = await readFile(path.join(folder, file), "utf8");
      for (const match of text.matchAll(/["']([a-z0-9]+(?:-[a-z0-9]+)*)["']/g)) names.add(match[1]);
    }
  }
  return names;
}

async function sprite(files, viewBox) {
  const symbols = files.map(([name, svg]) => {
    const inner = svg
      .replace(/<!--[\s\S]*?-->/g, "")
      .replace(/^[\s\S]*?<svg[^>]*>/, "")
      .replace(/<\/svg>\s*$/, "")
      .replace(/\s+/g, " ")
      .trim();
    return `<symbol id="${name}" viewBox="${viewBox}">${inner}</symbol>`;
  });
  return `<svg xmlns="http://www.w3.org/2000/svg">${symbols.join("")}</svg>`;
}

async function icons() {
  const source = path.join(path.dirname(require.resolve("lucide-static/package.json")), "icons");
  const available = new Set(await readdir(source));
  const files = [];
  for (const name of [...(await usedIcons())].sort()) {
    if (available.has(`${name}.svg`)) {
      files.push([name, await readFile(path.join(source, `${name}.svg`), "utf8")]);
    }
  }
  await writeFile(path.join(out, "icons.svg"), await sprite(files, "0 0 24 24"));
}

async function drawings() {
  const source = path.join(here, "src/products");
  const files = [];
  for (const file of (await readdir(source)).sort()) {
    files.push([path.basename(file, ".svg"), await readFile(path.join(source, file), "utf8")]);
  }
  await writeFile(path.join(out, "products.svg"), await sprite(files, "0 0 48 48"));
}

function styles() {
  const cli = path.join(
    path.dirname(require.resolve("@tailwindcss/cli/package.json")),
    "dist/index.mjs",
  );
  const args = [
    cli,
    "-i",
    path.join(here, "src/app.css"),
    "-o",
    path.join(out, "app.css"),
    "--minify",
  ];
  execFileSync(process.execPath, args, { cwd: here, stdio: ["ignore", "ignore", "inherit"] });
}

async function fonts() {
  const wanted = [
    ["@fontsource-variable/ibm-plex-sans", "ibm-plex-sans-latin-wght-normal.woff2"],
    ["@fontsource/ibm-plex-mono", "ibm-plex-mono-latin-400-normal.woff2"],
    ["@fontsource/ibm-plex-mono", "ibm-plex-mono-latin-500-normal.woff2"],
  ];
  await mkdir(path.join(out, "fonts"), { recursive: true });
  for (const [name, file] of wanted) {
    const folder = path.join(here, "node_modules", name, "files");
    await cp(path.join(folder, file), path.join(out, "fonts", file));
  }
}

const options = {
  absWorkingDir: here,
  bundle: true,
  chunkNames: "chunk-[hash]",
  entryPoints: ["src/main.ts"],
  format: "esm",
  legalComments: "none",
  metafile: true,
  minify: true,
  outdir: out,
  sourcemap: watch,
  splitting: true,
  target: "es2022",
};

await rm(out, { recursive: true, force: true });
await mkdir(out, { recursive: true });
await cp(path.join(here, "src/logo.svg"), path.join(out, "logo.svg"));
await Promise.all([icons(), drawings(), fonts()]);
styles();
if (watch) {
  const context = await esbuild.context(options);
  await context.watch();
  const { watch: watchFiles } = await import("node:fs");
  let waiting;
  for (const folder of [templates, path.join(here, "src")]) {
    watchFiles(folder, { recursive: true }, () => {
      clearTimeout(waiting);
      waiting = setTimeout(async () => {
        styles();
        await icons();
        await drawings();
      }, 150);
    });
  }
} else {
  const result = await esbuild.build(options);
  for (const [file, { bytes }] of Object.entries(result.metafile.outputs)) {
    console.info(`${(bytes / 1024).toFixed(0).padStart(6)} KB  ${path.basename(file)}`);
  }
}
