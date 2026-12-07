export interface R2CheckConfig { endpoint: string; bucket: string; accessKeyId: string; secretAccessKey: string; region?: string; origins?: string[]; retentionDays?: number | null; skipConfig?: boolean }
export interface R2CheckResult { name: string; status: "PASS" | "FAIL" | "SKIP"; note: string; ms: number }
export interface R2CheckSummary { pass: number; fail: number; skip: number; results: R2CheckResult[] }
export const CHECK_NAMES: string[];
export function makeRedactor(values: (string | undefined)[]): (text: string) => string;
export function runR2Check(cfg: R2CheckConfig, io?: { out?: (line: string) => void; fetchFn?: typeof fetch }): Promise<R2CheckSummary>;
