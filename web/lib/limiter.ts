const MAX_KEYS = 20000;

/** Sliding window per key: at most `limit` events in `windowSeconds`. In-process; the site runs as one server. */
class RateLimiter {
  private events = new Map<string, number[]>();

  constructor(
    private limit: number,
    private windowSeconds: number,
  ) {}

  allow(key: string): boolean {
    const now = Date.now() / 1000;
    const recent = (this.events.get(key) ?? []).filter((t) => now - t < this.windowSeconds);
    const allowed = recent.length < this.limit;
    if (allowed) recent.push(now);
    // set again at the end, so the map runs from the key seen longest ago to the newest, and a blocked key stays blocked through a flood of new ones
    this.events.delete(key);
    this.events.set(key, recent);
    if (this.events.size > MAX_KEYS) {
      // the keys seen longest ago go, the ones past their window first among them, so the map stays bounded and this runs once per MAX_KEYS / 2 new keys
      for (const k of this.events.keys()) {
        if (this.events.size <= MAX_KEYS / 2) break;
        this.events.delete(k);
      }
    }
    return allowed;
  }
}

export const apiLimiter = new RateLimiter(240, 60); // dashboard and connect API calls per client
export const pollLimiter = new RateLimiter(1200, 60); // OAuth token requests per client: about 100 players asked about every five seconds
export const oauthLimiter = new RateLimiter(20, 600); // Discord sign-in callbacks per client
export const verifyLimiter = new RateLimiter(30, 600); // Turnstile checks per client
export const feedbackLimiter = new RateLimiter(5, 600); // feedback form answers per client
