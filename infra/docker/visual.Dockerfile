# Screenshot tests of the web app (`make test-visual`). Build context: repo root.
# The Makefile passes the version of @playwright/test in web/package.json, so the browser and fonts match it.
ARG PLAYWRIGHT_VERSION

# Install and build on the project's own Node (same steps as web.Dockerfile).
FROM node:22.23.5-slim AS build
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
WORKDIR /app/web
COPY web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY web ./
RUN pnpm exec vite build
# Docker keeps the checkout's file modes, and the tests don't run as root: a private checkout must stay readable.
RUN find . -name node_modules -prune -o -exec chmod a+rX {} +

FROM mcr.microsoft.com/playwright:v${PLAYWRIGHT_VERSION}-noble
# The image's default sans-serif has no bold, which would hide font weight changes. Liberation Sans has one.
COPY infra/docker/visual-fonts.conf /etc/fonts/local.conf
RUN chmod a+r /etc/fonts/local.conf
WORKDIR /app/web
COPY --from=build /app/web ./
# The container runs as the caller's user, which has no home folder in the image.
ENV HOME=/tmp
ENTRYPOINT ["node_modules/.bin/playwright", "test"]
