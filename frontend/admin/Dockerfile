# Web admin (Next.js) — three stages: dependencies, production build, runtime.
# The runtime image contains only what `next start` needs and runs as a
# non-root user.

FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:22-alpine AS build
WORKDIR /app
# Next.js stores the API proxy rule (rewrites in next.config.ts) in the build
# output, so the address of the api service must be known at build time: a
# runtime-only API_PROXY_ORIGIN is ignored and every /api/v1 request gets 500.
ARG API_PROXY_ORIGIN=http://api:8000
# The browser calls the API on the same origin (an empty NEXT_PUBLIC_API_BASE_URL
# means relative /api/v1 URLs). It is inlined at build time: without it the code
# falls back to http://localhost:8001 and sign-in fails in every browser.
ENV NEXT_TELEMETRY_DISABLED=1 \
    API_PROXY_ORIGIN=$API_PROXY_ORIGIN \
    NEXT_PUBLIC_API_BASE_URL=""
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=build /app/package.json ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/.next ./.next
COPY --from=build /app/public ./public
RUN addgroup -S nextjs && adduser -S nextjs -G nextjs \
    && chown -R nextjs:nextjs /app
USER nextjs
EXPOSE 3000
CMD ["npm", "start", "--", "-p", "3000", "-H", "0.0.0.0"]
