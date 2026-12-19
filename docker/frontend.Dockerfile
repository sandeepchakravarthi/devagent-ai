# DevAgent AI frontend: build with Node, serve with nginx.
# Build from the repository root:  docker build -f docker/frontend.Dockerfile -t devagent-frontend .
FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG VITE_API_BASE_URL=""
ARG VITE_API_PREFIX="/api/v1"
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL VITE_API_PREFIX=$VITE_API_PREFIX
RUN npm run build

FROM nginx:1.29-alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
