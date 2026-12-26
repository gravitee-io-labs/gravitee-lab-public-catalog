FROM node:26.15.0-alpine3.24@sha256:5ad993aa6dbdfde1ee44f2e9d3cfba127e9985815965d4269b7ade77b54a8392
# curl and jq for the demo's commands, and bash, which Claude Code needs on Alpine
RUN apk add --no-cache bash curl jq \
 && npm install -g --no-fund --no-audit @anthropic-ai/claude-code@2.1.332 \
 && npm cache clean --force
# Ethan, the developer whose terminal this is, works in a folder of his own
RUN adduser -D -u 10001 -h /home/ethan -s /bin/sh ethan \
 && mkdir /home/ethan/work && chown ethan:ethan /home/ethan/work
# Claude Code's first-run state: the work folder trusted, and its settings
COPY --chown=ethan:ethan files/claude.json /home/ethan/.claude.json
COPY --chown=ethan:ethan files/settings.json /home/ethan/.claude/settings.json
# Claude Code's onboarding (theme, sign-in) is skipped: the terminal opens on a session that is ready
ENV IS_DEMO=1
USER ethan
WORKDIR /home/ethan/work
ENTRYPOINT ["sleep", "infinity"]
