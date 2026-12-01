# Build stage
FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci || npm install
COPY frontend/ .
RUN npm run build

# Serve stage
FROM nginx:1.27-alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY docker/pecunia-headers.conf /etc/nginx/snippets/pecunia-headers.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
