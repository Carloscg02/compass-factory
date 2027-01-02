// Local visual capture command: one Playwright run, clean flat output directory.
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

export const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{0,63}$/;

export const SUPPORTED_PROJECTS = Object.freeze({
  mobile: Object.freeze({ width: 375, height: 812 }),
  desktop: Object.freeze({ width: 1280, height: 800 }),
});

export const VISUAL_DIR_PARTS = Object.freeze(['test-results', 'visual']);

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

function isInside(parent, child) {
  const relative = path.relative(parent, child);
  return relative !== '' && !relative.startsWith('..') && !path.isAbsolute(relative);
}

function lstatOrNull(target) {
  try {
    return fs.lstatSync(target);
  } catch (error) {
    if (error && error.code === 'ENOENT') return null;
    throw error;
  }
}

/**
 * Clean and recreate only `test-results/visual/`, never following symlinks out of it.
 */
export function resetVisualDir(webRoot) {
  const root = path.resolve(webRoot);
  const resultsDir = path.join(root, ...VISUAL_DIR_PARTS.slice(0, -1));
  const visualDir = path.join(root, ...VISUAL_DIR_PARTS);

  const rootStat = lstatOrNull(root);
  if (!rootStat || !rootStat.isDirectory() || rootStat.isSymbolicLink()) {
    throw new Error(`Raíz web no válida: ${root}`);
  }

  const resultsStat = lstatOrNull(resultsDir);
  if (resultsStat) {
    if (resultsStat.isSymbolicLink() || !resultsStat.isDirectory()) {
      throw new Error(`Se rechaza ${resultsDir} porque no es un directorio real.`);
    }
  } else {
    fs.mkdirSync(resultsDir, { recursive: true });
  }

  const visualStat = lstatOrNull(visualDir);
  if (visualStat) {
    if (visualStat.isSymbolicLink()) {
      fs.unlinkSync(visualDir);
    } else if (visualStat.isDirectory()) {
      fs.rmSync(visualDir, { recursive: true, force: true });
    } else {
      fs.unlinkSync(visualDir);
    }
  }

  fs.mkdirSync(visualDir, { recursive: true });
  const createdStat = fs.lstatSync(visualDir);
  if (createdStat.isSymbolicLink() || !createdStat.isDirectory()) {
    throw new Error(`No se pudo crear un directorio local real en ${visualDir}.`);
  }
  const realRoot = fs.realpathSync(root);
  const realResults = fs.realpathSync(resultsDir);
  const realVisual = fs.realpathSync(visualDir);
  if (!isInside(realRoot, realResults) || !isInside(realResults, realVisual)) {
    throw new Error(`La carpeta de capturas queda fuera de ${resultsDir}: ${realVisual}`);
  }
  return visualDir;
}

export function parseArgs(argv) {
  const positionals = [];
  const labels = [];
  const projects = [];
  const errors = [];

  for (let index = 0; index < argv.length; index += 1) {
    const raw = argv[index];
    if (raw.startsWith('--labels=')) {
      labels.push(...raw.slice('--labels='.length).split(','));
      continue;
    }
    if (raw === '--labels') {
      const value = argv[index + 1];
      if (value === undefined) {
        errors.push('Falta el valor de --labels.');
        index += 1;
        continue;
      }
      labels.push(...value.split(','));
      index += 1;
      continue;
    }
    if (raw.startsWith('--project=')) {
      projects.push(raw.slice('--project='.length));
      continue;
    }
    if (raw === '--project') {
      const value = argv[index + 1];
      if (value === undefined) {
        errors.push('Falta el valor de --project.');
        index += 1;
        continue;
      }
      projects.push(value);
      index += 1;
      continue;
    }
    if (raw.startsWith('-')) {
      errors.push(`Opción no reconocida: ${raw}`);
      continue;
    }
    positionals.push(raw);
  }

  if (positionals.length !== 1) {
    errors.push('Indica exactamente una spec de Playwright.');
  }
  const spec = positionals[0] ?? '';
  if (spec && (spec.includes('\0') || spec.split(/[\\/]/).includes('..') || path.isAbsolute(spec))) {
    errors.push(`Spec no válida: ${spec}`);
  }

  const normalizedLabels = [];
  for (const entry of labels) {
    const value = entry.trim();
    if (!value) {
      errors.push('Las etiquetas no pueden estar vacías.');
      continue;
    }
    if (!SLUG_PATTERN.test(value)) {
      errors.push(`Etiqueta no válida: ${value} (esperado ${SLUG_PATTERN}).`);
      continue;
    }
    if (!normalizedLabels.includes(value)) normalizedLabels.push(value);
  }
  if (normalizedLabels.length < 1 || normalizedLabels.length > 2) {
    errors.push('Selecciona 1 o 2 etiquetas válidas con --labels=etiqueta[,etiqueta].');
  }

  const normalizedProjects = [];
  for (const entry of projects) {
    const value = entry.trim();
    if (!Object.hasOwn(SUPPORTED_PROJECTS, value)) {
      errors.push(`Proyecto no válido: ${value} (admitidos: ${Object.keys(SUPPORTED_PROJECTS).join(', ')}).`);
      continue;
    }
    if (!normalizedProjects.includes(value)) normalizedProjects.push(value);
  }
  if (normalizedProjects.length === 0) {
    normalizedProjects.push(...Object.keys(SUPPORTED_PROJECTS));
  }

  if (normalizedLabels.length > 0 && normalizedProjects.length > 0) {
    const combinations = normalizedLabels.length * normalizedProjects.length;
    if (combinations > 2) {
      errors.push('Selecciona como máximo 2 combinaciones de etiqueta y proyecto por invocación.');
    }
  }

  if (errors.length > 0) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    spec,
    labels: normalizedLabels,
    projects: normalizedProjects,
    combinations: normalizedLabels.flatMap((label) =>
      normalizedProjects.map((project) => ({ label, project })),
    ),
  };
}

export function inspectPngFile(file) {
  const stat = lstatOrNull(file);
  if (!stat) return { ok: false, code: 'missing', message: 'no existe' };
  if (stat.isSymbolicLink() || !stat.isFile()) {
    return { ok: false, code: 'not-file', message: 'no es un archivo regular' };
  }
  if (stat.size === 0) return { ok: false, code: 'empty', message: 'archivo vacío (0 bytes)', stat };
  if (stat.size < 33) {
    return { ok: false, code: 'corrupt', message: `PNG corrupto o truncado (${stat.size} bytes)`, stat };
  }
  const header = Buffer.alloc(33);
  const fd = fs.openSync(file, 'r');
  try {
    const read = fs.readSync(fd, header, 0, header.length, 0);
    if (read !== header.length) {
      return { ok: false, code: 'corrupt', message: 'PNG truncado al leer la cabecera', stat };
    }
  } finally {
    fs.closeSync(fd);
  }
  if (!header.subarray(0, 8).equals(PNG_SIGNATURE)) {
    return { ok: false, code: 'corrupt', message: 'cabecera PNG inválida', stat };
  }
  const ihdrLength = header.readUInt32BE(8);
  const ihdrType = header.subarray(12, 16).toString('ascii');
  if (ihdrLength !== 13 || ihdrType !== 'IHDR') {
    return { ok: false, code: 'corrupt', message: 'bloque IHDR ausente o inválido', stat };
  }
  const width = header.readUInt32BE(16);
  const height = header.readUInt32BE(20);
  if (width <= 0 || height <= 0) {
    return { ok: false, code: 'corrupt', message: `dimensiones inválidas ${width}x${height}`, stat };
  }
  return { ok: true, width, height, size: stat.size, stat };
}

export function verifyCaptures(dir, combinations, startedAt = 0) {
  const files = [];
  const errors = [];
  for (const { label, project } of combinations) {
    const expected = SUPPORTED_PROJECTS[project];
    const file = path.join(dir, `${label}-${project}.png`);
    const info = inspectPngFile(file);
    if (!info.ok) {
      errors.push(`No hay captura válida para ${label}/${project} en ${file}: ${info.message}`);
      continue;
    }
    if (startedAt > 0 && info.stat.mtimeMs + 1000 < startedAt) {
      errors.push(`La captura ${file} es anterior a esta ejecución.`);
      continue;
    }
    if (expected && (info.width !== expected.width || info.height !== expected.height)) {
      errors.push(
        `Dimensiones inesperadas en ${file}: ${info.width}x${info.height} ` +
          `(esperado ${expected.width}x${expected.height} para ${project}).`,
      );
      continue;
    }
    files.push({ file, label, project, width: info.width, height: info.height, size: info.size });
  }
  return { ok: errors.length === 0, files, errors };
}

function usage() {
  return [
    'Uso: npm --prefix web run visual:capture -- <spec> --labels=etiqueta[,etiqueta] [--project=mobile] [--project=desktop]',
    'Ejemplo: npm --prefix web run visual:capture -- order-contract.spec.ts --labels=order-contract-ready-light --project=mobile --project=desktop',
  ].join('\n');
}

export function runVisualCapture(options = {}) {
  const webRoot = path.resolve(options.webRoot ?? path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..'));
  const argv = options.argv ?? process.argv.slice(2);
  const baseEnv = options.env ?? process.env;
  const stdout = options.stdout ?? ((text) => process.stdout.write(`${text}\n`));
  const stderr = options.stderr ?? ((text) => process.stderr.write(`${text}\n`));
  const spawn = options.spawn ?? spawnSync;

  let visualDir;
  try {
    visualDir = resetVisualDir(webRoot);
  } catch (error) {
    stderr(`[visual:capture] ERROR: no se pudo preparar la carpeta local: ${error.message}`);
    return 1;
  }
  stdout(`[visual:capture] Carpeta local limpia: ${visualDir}`);

  const parsed = parseArgs(argv);
  if (!parsed.ok) {
    for (const error of parsed.errors) stderr(`[visual:capture] ERROR: ${error}`);
    stderr(usage());
    return 2;
  }

  const childEnv = { ...baseEnv };
  delete childEnv.COMPASS_ARTIFACTS_DIR;
  delete childEnv.COMPASS_EVIDENCE_LABELS;
  childEnv.KBAND_VISUAL_LABELS = parsed.labels.join(',');

  const runnerArgs = [
    'test',
    parsed.spec,
    ...parsed.projects.map((project) => `--project=${project}`),
  ];
  const startedAt = Date.now();
  const runner = path.join(webRoot, 'node_modules', '.bin', 'playwright');
  let result;
  try {
    result = spawn(runner, runnerArgs, { cwd: webRoot, env: childEnv, stdio: 'inherit' });
  } catch (error) {
    stderr(`[visual:capture] ERROR: no se pudo lanzar Playwright: ${error.message}`);
    return 1;
  }

  const runnerFailed = Boolean(
    !result || result.error || result.signal || result.status === null || result.status !== 0,
  );
  if (runnerFailed) {
    const detail = !result
      ? 'sin resultado'
      : result.error
        ? result.error.message
        : result.signal
          ? `señal ${result.signal}`
          : `código ${result.status}`;
    stderr(`[visual:capture] ERROR: Playwright falló (${detail}).`);
  }

  const verification = verifyCaptures(visualDir, parsed.combinations, startedAt);
  for (const error of verification.errors) stderr(`[visual:capture] ERROR: ${error}`);
  for (const item of verification.files) {
    stdout(`[visual:capture] Captura: ${item.file} (${item.width}x${item.height}, ${item.size} bytes)`);
  }

  if (runnerFailed) return result?.status && result.status !== 0 ? result.status : 1;
  if (!verification.ok) return 3;
  return 0;
}

const isDirectRun =
  process.argv[1] !== undefined &&
  fs.realpathSync(path.resolve(process.argv[1])) === fs.realpathSync(fileURLToPath(import.meta.url));

if (isDirectRun) {
  process.exitCode = runVisualCapture();
}
