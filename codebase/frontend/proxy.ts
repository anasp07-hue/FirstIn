import { NextResponse, type NextRequest } from "next/server";

// The pages are rendered on this server from the local API, so this server needs the same
// protection as the API: refuse requests addressed to any other hostname. A hostile site can point
// its own name at 127.0.0.1 (DNS rebinding) and would otherwise read the rendered HTML.
const ALLOWED_HOSTS = ["localhost", "127.0.0.1"];

export function proxy(request: NextRequest) {
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "").toLowerCase();
  if (!ALLOWED_HOSTS.includes(host)) {
    return new NextResponse("Host not allowed", { status: 403 });
  }
  return NextResponse.next();
}
