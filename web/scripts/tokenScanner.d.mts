export interface TokenViolation {
  file: string;
  line: number;
  match: string;
  rule: string;
}

export function scanContent(content: string, filePath: string): TokenViolation[];
export function collectSourceFiles(rootDir: string, excludedDirs?: string[]): string[];
