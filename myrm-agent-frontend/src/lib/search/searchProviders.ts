/**
 * The providers Settings offers for one search configuration: every provider that still takes new configurations,
 * plus the provider the edited configuration already uses, so a configuration that exists keeps its provider listed
 * and reads, saves and searches as before.
 */
export function offerableSearchProviders<T extends { slug: string; acceptsNewConfig: boolean }>(
  providers: readonly T[],
  currentSlug: string | null | undefined,
): T[] {
  return providers.filter((entry) => entry.acceptsNewConfig || entry.slug === currentSlug);
}
