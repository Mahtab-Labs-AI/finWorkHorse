# Development image for the web app, used by docker-compose.yml (`make dev`). Build context: repo root.
FROM node:22.23.5-slim

# pnpm comes from package.json "packageManager" through corepack.
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable

WORKDIR /app/web
RUN chown node:node /app/web
# Not root, so Vite can write its cache in node_modules/.vite.
USER node

COPY --chown=node:node web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

COPY --chown=node:node web ./

EXPOSE 5173
# All interfaces, so the published port reaches it. On the host, Vite listens on 127.0.0.1 only.
CMD ["pnpm", "dev", "--host"]
