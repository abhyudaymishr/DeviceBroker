// BROKER is an HTTP VPC Service bound to the console on the broker host.
import dashboard from "./dashboard.html";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const fail = (status, error) =>
      Response.json({ error }, { status, headers: { "Cache-Control": "no-store" } });
    if (url.protocol !== "https:") return fail(403, "Open the HTTPS launch link.");
    if (request.method === "GET" && url.pathname === "/") {
      return new Response(dashboard, { headers: {
        "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
      } });
    }
    const isAction = request.method === "POST" && url.pathname === "/api/action";
    const isRead = request.method === "GET" && url.pathname === "/api/state";
    if (!isRead && !isAction) return fail(404, "Unknown route.");

    const token = request.headers.get("X-Console-Token") || "";
    if (!/^[A-Za-z0-9_-]{43}$/.test(token))
      return fail(403, "Open the broker's private launch link.");
    const headers = new Headers({ "X-Console-Token": token });

    let body;
    if (isAction) {
      if (request.headers.get("Origin") !== url.origin) return fail(403, "Invalid origin.");
      const length = request.headers.get("Content-Length") || "";
      const size = Number(length);
      if (!/^[0-9]{1,5}$/.test(length) || size <= 0 || size > 16384)
        return fail(400, "Invalid action length.");
      if (!request.body) return fail(400, "Incomplete action.");
      const reader = request.body.getReader();
      body = new Uint8Array(size);
      let received = 0;
      try {
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          if (received + value.byteLength > size) {
            await reader.cancel();
            return fail(400, "Invalid action length.");
          }
          body.set(value, received);
          received += value.byteLength;
        }
      } catch {
        return fail(400, "Incomplete action.");
      }
      if (received !== size) return fail(400, "Incomplete action.");
      headers.set("Origin", url.origin);
      headers.set("Content-Type", "application/json");
    }
    // The VPC service selects the private host and port. The URL supplies the
    // public Host expected by the console. The tunnel terminates on loopback.
    url.protocol = "http:";
    url.search = "";
    try {
      return await env.BROKER.fetch(url.toString(), {
        method: request.method, headers, body, redirect: "manual",
      });
    } catch {
      return fail(503, "The broker is offline. Reconnect its Cloudflare Tunnel.");
    }
  },
};
