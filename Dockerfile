# Use the verified source archive supplied in the private build context.
FROM node:26.13.1-bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends python3 git ca-certificates gcc libc6-dev musl-tools libatomic1
RUN npm install -g --ignore-scripts --no-audit --no-fund pnpm@11.28.5
WORKDIR /app
COPY prepare.py ./
COPY distribution/ distribution/
COPY frontend-enterprise/ frontend-enterprise/
COPY backend/vendor/harness-v3/ backend/vendor/harness-v3/
COPY dsh-42235f12.tar.gz /build/dsh.tar.gz
ENV BLUEJAY_DSH_ARCHIVE=/build/dsh.tar.gz
RUN python3 prepare.py --without-backend

FROM python:3.12-slim-bookworm AS app
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1
COPY --from=build /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY backend/ backend/
COPY distribution/ distribution/
COPY packaging/distribution/install_dependencies.py packaging/distribution/
COPY LICENSE ./
COPY --from=build /app/harness-engine /app/harness-engine
COPY --from=build /app/frontend-enterprise/dist /app/frontend-enterprise/dist
COPY --from=build /app/edge-dist /app/edge-dist
RUN pip install --no-cache-dir ./backend && python packaging/distribution/install_dependencies.py
RUN useradd --uid 10001 --create-home bluejay && mkdir /data && chown bluejay:bluejay /data
COPY --from=build --chmod=755 /app/harness-engine/native/system/packages/linux-x64/bin/landlock-run /usr/local/bin/bluejay-landlock
ENV BLUEJAY_DSH_RC5=1 HARNESS_V3_ROOT=/app/harness-engine
USER bluejay
ENV PYTHONPATH=/app/backend/src ULTRARAG_DATA_DIR=/data BLUEJAY_BIND=0.0.0.0 BLUEJAY_CONTAINER=1
VOLUME ["/data"]
EXPOSE 8787
HEALTHCHECK --interval=15s --timeout=5s --start-period=45s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/chat/',timeout=4).close()"]
WORKDIR /app/backend
CMD ["python", "bluejay_start.py"]
