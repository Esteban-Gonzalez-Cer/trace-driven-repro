/** The page's two public settings, checked before anything else runs. */

export interface Config {
  url: string;
  key: string;
}

const PROJECT = /^https:\/\/[a-z0-9]{8,40}\.supabase\.co$/;
const LOCAL = /^http:\/\/(127\.0\.0\.1|localhost):\d{2,5}$/;

export class ConfigError extends Error {}

export function readConfig(env: Record<string, string | undefined>): Config {
  const url = (env.VITE_SUPABASE_URL ?? "").trim().replace(/\/$/, "");
  const key = (env.VITE_SUPABASE_PUBLISHABLE_KEY ?? "").trim();
  if (!PROJECT.test(url) && !LOCAL.test(url)) {
    throw new ConfigError("VITE_SUPABASE_URL must be https://<project-ref>.supabase.co");
  }
  if (key.startsWith("sb_secret_") || /service_role/.test(key)) {
    // The page is public: a secret key here would give anyone full access to the database.
    throw new ConfigError("This is a SECRET key. The dashboard takes the publishable key only.");
  }
  if (!key.startsWith("sb_publishable_")) {
    throw new ConfigError("VITE_SUPABASE_PUBLISHABLE_KEY must be a publishable key (sb_publishable_…)");
  }
  return { url, key };
}
