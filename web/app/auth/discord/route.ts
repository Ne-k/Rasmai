import { authorizeUrl } from "@/lib/discord";
import { oauthReady } from "@/lib/env";
import { startSignIn } from "@/lib/signin";

export const GET = (request: Request) => startSignIn(request, "discord", oauthReady(), (flow) => authorizeUrl(flow.state));
