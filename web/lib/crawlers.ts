// robots.txt tokens that no crawler ever sends as a user agent, so they can be asked but not refused
const TOKEN_ONLY = ["Google-Extended", "Applebot-Extended"];

export const AI_CRAWLERS = [
  "GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-User", "Claude-SearchBot", "anthropic-ai", "Claude-Web",
  "Google-Extended", "Applebot-Extended", "PerplexityBot", "Perplexity-User", "Bytespider", "CCBot", "Amazonbot",
  "meta-externalagent", "meta-externalfetcher", "FacebookBot", "Diffbot", "cohere-ai", "cohere-training-data-crawler",
  "YouBot", "Timpibot", "ImagesiftBot", "omgili", "omgilibot", "DuckAssistBot", "MistralAI-User", "AI2Bot", "Ai2Bot-Dolma",
  "Kangaroo Bot", "PanguBot", "Webzio-Extended", "img2dataset",
];

const escape = (name: string) => name.replace(/[.*+?^${}()|[\]\\-]/g, "\\$&");

export const AI_CRAWLER_AGENT = new RegExp(
  `\\b(?:${AI_CRAWLERS.filter((name) => !TOKEN_ONLY.includes(name)).map(escape).join("|")})\\b`, "i");
