FROM node:24-alpine AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
COPY docs/lab-results.json /app/docs/lab-results.json
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
COPY --from=web /app/web/dist ./web/dist
USER nobody
EXPOSE 8000
CMD ["payout-ledger", "serve", "--host", "0.0.0.0"]
