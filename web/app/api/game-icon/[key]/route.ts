import { json } from "@/lib/http";
import { internal, passthrough, unavailable } from "@/lib/internal";

type Params = { params: Promise<{ key: string }> };

/** One of the game's icons by Rasmai's name for it, through the bot; the pattern only screens the shape, the bot holds the list of names. */
export async function GET(_request: Request, { params }: Params) {
  const { key } = await params;
  if (!/^[a-z]{2,6}-[a-z0-9]{1,8}$/.test(key)) return json(404, { ok: false, error: "not_found" });
  try {
    return passthrough(await internal(`/internal/game-icon/${key}`));
  } catch {
    return unavailable();
  }
}
