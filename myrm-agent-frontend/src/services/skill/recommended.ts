/**
 * Recommended skills shelf client.
 *
 * [INPUT] lib/api::apiRequest (POS: authenticated HTTP client; relays the UI language as Accept-Language)
 * [INPUT] skill/discovery::DiscoverySearchResponse (POS: the shelf has the shape of a search response)
 * [OUTPUT] listRecommendedSkills: the curated third-party shelf, described in the UI language
 * [POS] Frontend client for GET /skills/discovery/recommended. The Discover tab shows it while the search box is
 *       empty; an entry previews and installs through the same discovery routes as any search result.
 */

import { apiRequest } from '@/lib/api';
import type { DiscoverySearchResponse } from './discovery';

export async function listRecommendedSkills(): Promise<DiscoverySearchResponse> {
  return apiRequest<DiscoverySearchResponse>('/skills/discovery/recommended');
}
