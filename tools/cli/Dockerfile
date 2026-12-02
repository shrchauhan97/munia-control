FROM node:24.16.0-bookworm-slim

RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN npm install --global --no-audit --no-fund @airwallex/cli@0.5.2 \
    && airwallex --version \
    && npm cache clean --force

COPY login-bridge.mjs /opt/airwallex/login-bridge.mjs

ENV DISABLE_TELEMETRY=1
USER node
WORKDIR /work
ENTRYPOINT ["airwallex"]
