FROM node:22-bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends python3 git ca-certificates gcc libc6-dev
WORKDIR /app
COPY . .
RUN gcc -Os -s harness-engine/native/landlock-run/packages/entry/src/main.c -o /bluejay-landlock
RUN corepack enable && python3 prepare.py --without-backend

FROM python:3.12-slim-bookworm AS app
COPY --from=build /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY --from=build /app /app
RUN pip install --no-cache-dir ./backend && python packaging/distribution/install_dependencies.py
RUN useradd --uid 10001 --create-home bluejay && mkdir /data && chown bluejay:bluejay /data
COPY --from=build /bluejay-landlock /usr/local/bin/bluejay-landlock
COPY --chmod=755 backend/bluejay_landlock.py /app/harness-engine/native/landlock-run/packages/linux-x64/bin/landlock-run
RUN sed -i 's/\r$//' /app/harness-engine/native/landlock-run/packages/linux-x64/bin/landlock-run
USER bluejay
ENV PYTHONPATH=/app/backend/src ULTRARAG_DATA_DIR=/data BLUEJAY_BIND=0.0.0.0 BLUEJAY_CONTAINER=1
VOLUME ["/data"]
EXPOSE 8787
HEALTHCHECK --interval=15s --timeout=5s --start-period=45s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/chat/',timeout=4).close()"]
WORKDIR /app/backend
CMD ["python", "bluejay_start.py"]
