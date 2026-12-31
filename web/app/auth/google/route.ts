import { googleReady } from "@/lib/env";
import { authorizeUrl } from "@/lib/google";
import { startSignIn } from "@/lib/signin";

export const GET = (request: Request) => startSignIn(request, "google", googleReady(), authorizeUrl);
