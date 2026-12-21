# Who can use Niwa

[Back to the README](../README.md)

Here the **owner** is the person whose vault it is, and a **room** is one Machiya app (Niwa is the garden).

- **You, on localhost:** `NIWA_AUTH=open` with `NIWA_BIND=127.0.0.1`, as in the [Quickstart](../README.md#quickstart). No login: anyone who
  reaches the port can publish, so keep it on your own machine.
- **People on your tailnet:** bind `127.0.0.1`, put `tailscale serve` in front, and list their Tailscale logins in
  `NIWA_USERS` (`NIWA_AUTH=tailscale`, the default; `*` is anyone, unset is nobody). The header is only as good as
  the way in: on any address but `127.0.0.1`, Niwa refuses to start unless `NIWA_TRUSTED_PROXIES` names the proxy.
- **People, agents and [Shiori](https://github.com/machiya-kobo/shiori) devices with their own sign-in:** Machiya's identity file.
  `python3 -m vaultkit.identity setup` prints the settings. See
  [Machiya's identity guide](https://github.com/machiya-kobo/machiya/blob/main/docs/identity.md) (Python 3.11 or later).
- **Nogon's users:** `NIWA_AUTH=nogon` signs people in with their Nogon account through Machiya's sign-in helper
  ([the guide](https://github.com/machiya-kobo/machiya/blob/main/docs/identity.md#nogon-sign-in-authnogon)). Only
  accounts in `NIWA_NOGON_USERS` get in. Your browser publishes and tends; a token, or an app signed in to your
  account, only reads and suggests (0.25.1). While sign-in is down, the owner's Tailscale login in `NIWA_USERS` gets in
  with a banner; a signed-out browser never does. Bind `127.0.0.1` behind `tailscale serve`, or on another address name the
  proxy in `NIWA_TRUSTED_PROXIES`: with the tailscale fallback it refuses to start otherwise.
- **Anyone, on the public web (optional):** set `NIWA_PUBLIC_PORT` and `NIWA_GARDEN_URL`, and put a TLS proxy (Caddy,
  a Cloudflare Tunnel, Tailscale Funnel) in front of that port. It serves the published notes, their tags and images,
  the stream and the feed. No sign-in, desk, queue, settings, writes or cookies, and nothing from [Konbini](https://github.com/machiya-kobo/konbini), [Kura](https://github.com/machiya-kobo/kura) or Nogon.

Each mode's settings are under [Settings](settings.md). `/api/status` is always open.
