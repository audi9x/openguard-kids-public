import catalog from '../../supabase/functions/_shared/website-classification.json';
import type { WebCategory } from '../state/types';

/** Shared static catalog; parent overrides and mandatory exemptions take priority. */
export const BASE_CLASSIFICATION = catalog.entries.map(entry => ({
  hostname: entry.hostname,
  category: entry.category as WebCategory,
}));
