export const SLUG_PATTERN: RegExp;
export const SUPPORTED_PROJECTS: Readonly<Record<'mobile' | 'desktop', Readonly<{ width: number; height: number }>>>;
export const VISUAL_DIR_PARTS: readonly string[];

export interface CaptureCombination {
  label: string;
  project: string;
}

export interface ParsedArgs {
  ok: boolean;
  errors?: string[];
  spec?: string;
  labels?: string[];
  projects?: string[];
  combinations?: CaptureCombination[];
}

export function resetVisualDir(webRoot: string): string;
export function parseArgs(argv: string[]): ParsedArgs;

export interface PngInfo {
  ok: boolean;
  code?: string;
  message?: string;
  width?: number;
  height?: number;
  size?: number;
  stat?: import('node:fs').Stats;
}

export function inspectPngFile(file: string): PngInfo;

export interface VerifiedFile {
  file: string;
  label: string;
  project: string;
  width: number;
  height: number;
  size: number;
}

export function verifyCaptures(
  dir: string,
  combinations: CaptureCombination[],
  startedAt?: number,
): { ok: boolean; files: VerifiedFile[]; errors: string[] };

export interface RunVisualCaptureOptions {
  webRoot?: string;
  argv?: string[];
  env?: NodeJS.ProcessEnv;
  stdout?: (text: string) => void;
  stderr?: (text: string) => void;
  spawn?: (
    command: string,
    args: string[],
    options: { cwd: string; env: NodeJS.ProcessEnv; stdio: 'inherit' },
  ) => { status?: number | null; signal?: string | null; error?: Error | null };
}

export function runVisualCapture(options?: RunVisualCaptureOptions): number;
