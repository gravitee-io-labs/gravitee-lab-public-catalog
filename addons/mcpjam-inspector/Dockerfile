# MCPJam Inspector, from its npm package: the build that runs is the one published, without building its sources
FROM node:26.15.0-alpine3.24@sha256:5ad993aa6dbdfde1ee44f2e9d3cfba127e9985815965d4269b7ade77b54a8392

ARG MCPJAM_VERSION

# npm stays, for the STDIO servers an inspector starts with npx, at a release newer than the one Node bundles: what the bundled
# npm carries (undici, brace-expansion) would stay in the image unpatched
ARG NPM_VERSION=12.2.1

# MCPJam pins @convex-dev/auth to 0.0.96, which has critical flaws (GHSA-hmvv-g278-4x95, GHSA-8294-qrgq-r2pw...) that 0.0.100
# fixes. The inspector's code imports no @convex-dev package, so it is installed as a project whose override gives it the fixed
# release (a global install reads no override), and its command is linked onto the PATH
ARG CONVEX_AUTH_VERSION=0.0.100

# No browser download for the widget previews, and no local terminal (node-pty, optional): the add-on turns both off
WORKDIR /opt/mcpjam
RUN npm install -g "npm@${NPM_VERSION}" \
    && printf '{"private": true, "dependencies": {"@mcpjam/inspector": "%s"}, "overrides": {"@convex-dev/auth": "%s"}}\n' \
        "$MCPJAM_VERSION" "$CONVEX_AUTH_VERSION" > package.json \
    && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --omit=optional --no-fund --no-audit \
    && ln -s /opt/mcpjam/node_modules/.bin/inspector /usr/local/bin/inspector \
    && npm cache clean --force \
    && mkdir -p /home/node/.mcpjam && chown node:node /home/node/.mcpjam

COPY ollama-forward.js /opt/ollama-forward.js

# Listens on 0.0.0.0 and opens no browser, as in MCPJam's own image
ENV NODE_ENV=production DOCKER_CONTAINER=true
USER node
WORKDIR /home/node
EXPOSE 6274
CMD ["sh", "-c", "node /opt/ollama-forward.js & exec inspector"]
