export const OUTPUT_KEY_RE: RegExp;
export const MIN_RETENTION_SECONDS: number;
export interface SweepObject { key: string; modifiedAt: number }
export interface SweepStore { list(): AsyncIterable<SweepObject>; delete(key: string): Promise<void> }
export interface SweepResult { scanned: number; kept: number; foreign_skipped: number; expired: number; deleted: number; capped: boolean; dry_run: boolean }
export function sweepExpiredOutputs(store: SweepStore, opts?: { retentionSeconds?: number; now?: number; apply?: boolean; maxDelete?: number }): Promise<SweepResult>;
export function localStore(root: string): SweepStore;
export function s3Store(cfg: { endpoint: string; bucket: string; accessKeyId: string; secretAccessKey: string; region?: string }, inject?: { client?: unknown; sdk?: unknown }): Promise<SweepStore>;
