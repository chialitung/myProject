export interface StakeholderLike {
  id?: number | null;
  name?: string | null;
  role?: string | null;
  email?: string | null;
  note?: string | null;
  enabled?: boolean | number | null;
}

export function filterStakeholders<T extends StakeholderLike>(rows: readonly T[], query: string): T[] {
  const q = query.trim().toLowerCase();
  if (!q) return [...rows];
  return rows.filter((row) =>
    [row.name, row.role, row.email, row.note]
      .some((field) => String(field ?? '').toLowerCase().includes(q)),
  );
}

export function effectiveReporterId(
  rows: readonly StakeholderLike[],
  designatedId: number | null | undefined,
): number | null {
  if (designatedId != null) {
    const designated = rows.find((row) => row.id === designatedId && Boolean(row.enabled));
    if (designated && designated.id != null) return designated.id;
  }
  const firstEnabled = rows.find((row) => Boolean(row.enabled) && row.id != null);
  return firstEnabled && firstEnabled.id != null ? firstEnabled.id : null;
}
