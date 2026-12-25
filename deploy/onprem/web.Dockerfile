FROM node:22-bookworm-slim
LABEL org.opencontainers.image.source=https://github.com/Saurabhkadamn/GenDesign
WORKDIR /app
COPY package.json package-lock.json .npmrc ./
COPY apps/web/package.json apps/web/
COPY packages/core/package.json packages/core/
RUN npm ci
COPY tsconfig.json ./
COPY packages packages
COPY apps/web apps/web
# Next.js fixes the address of the API when it builds.
ENV NEXT_TELEMETRY_DISABLED=1 FORMA_API_ORIGIN=http://api:8000
RUN npm run build --workspace @forma/web && chown -R node:node apps/web/.next
USER node
WORKDIR /app/apps/web
CMD ["node", "/app/node_modules/next/dist/bin/next", "start", "--hostname", "0.0.0.0", "--port", "3000"]
