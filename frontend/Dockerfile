FROM node:20-alpine AS build
WORKDIR /app
# Reproducible install from the lockfile
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Leave /api/v1 for the bundled nginx proxy; pass --build-arg VITE_API_URL=https://... for a separate API host.
ARG VITE_API_URL=/api/v1
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

# Unprivileged nginx (listens on 8080, runs as a non-root user)
FROM nginxinc/nginx-unprivileged:stable-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080
