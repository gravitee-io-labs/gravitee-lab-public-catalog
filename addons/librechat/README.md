# LibreChat

[LibreChat](https://www.librechat.ai) is a chat client for people: they sign in, pick a model and use MCP servers. This
add-on runs it at http://localhost:3080 with everything set in one file, `librechat.yaml`, so that a playground can
put its models, its MCP servers and its sign-in behind the gateway.

## What it runs

| Service | What it is |
|---|---|
| `librechat` | LibreChat, with its database in the core's MongoDB (`librechat`) |
| `librechat-sso` | An nginx that publishes LibreChat (3080) and the sign-in pages of Access Management (3081), and serves Access Management to LibreChat over TLS (8443, inside Docker only) |
| `librechat-certs` | Makes the self-signed certificate of that TLS, once |

Why a proxy: LibreChat's OpenID client takes an `https` issuer only, and Access Management is served over `http` in the
lab. LibreChat reads it at `https://librechat-sso:8443/<domain>/oidc`; a browser signs in at `http://localhost:3081`.
The proxy also lets the Lab UI show LibreChat and the sign-in page in a frame, and adds to LibreChat's pages the Lab UI's
script that says which page they are on: Reload and Open in a new tab then load that page, never again a guide's link that
asked a question (`?prompt=...&submit=true`).

## Alone

Started alone, it has one endpoint, Ollama on this machine, and accounts kept by LibreChat (the first one made is its
administrator).

## With Access Management

Give it an application of a domain, with the redirect URI `http://localhost:3080/oauth/openid/callback`, the grants
`authorization_code` and `refresh_token`, the scope `offline_access` and `client_secret_post`. An agent application
cannot: Access Management gives no refresh token to an agent.

| Setting | What it is |
|---|---|
| `LIBRECHAT_OPENID_ISSUER` | `https://librechat-sso:8443/<domain>/oidc`; empty, no sign-in with a provider |
| `LIBRECHAT_OPENID_CLIENT_ID`, `LIBRECHAT_OPENID_CLIENT_SECRET` | The application |
| `LIBRECHAT_OPENID_SCOPE` | `openid profile email offline_access`: the refresh token is what lets LibreChat send the person's token to MCP servers (`{{LIBRECHAT_OPENID_ACCESS_TOKEN}}`) |
| `LIBRECHAT_LLM_URL`, `LIBRECHAT_LLM_KEY` | The model server of the endpoint of `librechat.yaml`: an LLM proxy of the gateway and the key of its application |
| `LIBRECHAT_VERSION` | `v0.8.8` |

A playground that includes the add-on sets these on the `librechat` service and mounts its own `librechat.yaml`
(the Gravitee AI Management Demo playground does). A gateway address in `mcpServers` must be listed in `mcpSettings.allowedAddresses`: LibreChat
refuses private addresses otherwise.

## What stays

The database `librechat` in the core's MongoDB and the volumes `data-librechat` and `data-librechat-certs`.
