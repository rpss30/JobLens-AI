export const DEFAULT_DATASET = "early_career_global";

export const LOCAL_DATASETS = [
  {
    value: "early_career_global",
    label: "Global early career",
    group: "Bundled datasets",
  },
  {
    value: "canada_snapshot",
    label: "Canada snapshot",
    group: "Bundled datasets",
  },
  {
    value: "local_sample",
    label: "Local sample",
    group: "Bundled datasets",
  },
];

/**
 * Reads the active dataset from a page's search params, falling back to the
 * early-career dataset, since new grads are who JobLens is mainly for.
 */
export function resolveDataset(value: string | string[] | undefined): string {
  if (Array.isArray(value)) {
    return value[0] ?? DEFAULT_DATASET;
  }

  return value?.trim() || DEFAULT_DATASET;
}

/**
 * Appends the active dataset to a link so a switched dataset survives
 * navigation. The sidebar links are bare paths, but the separator is chosen
 * rather than assumed so a href that already carries a query still works.
 */
export function withDataset(
  href: string,
  datasetName: string | null | undefined,
): string {
  if (!datasetName?.trim()) {
    return href;
  }

  const separator = href.includes("?") ? "&" : "?";

  return `${href}${separator}dataset=${encodeURIComponent(datasetName)}`;
}
