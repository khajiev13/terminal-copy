FROM python:3.12-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Upgrade the installer before resolving application or build dependencies.
RUN echo 'pip==26.3 --hash=sha256:f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13' \
    | python -m pip install --no-cache-dir --only-binary=:all: --no-deps --require-hashes -r /dev/stdin

FROM base AS release
WORKDIR /src
RUN python -m pip install --no-cache-dir uv==0.13.7
COPY . .
ARG BREW_LIVE=0
RUN if [ "$BREW_LIVE" = "1" ]; then python tools/build_release.py --brew-live; else python tools/build_release.py; fi
# Select the current version while retaining all previous wheels on the website.
RUN version="$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')" \
    && mkdir /current-wheel \
    && cp "site/releases/terminal_copy-${version}-py3-none-any.whl" /current-wheel/

FROM base AS client
COPY --from=release /current-wheel/ /tmp/current-wheel/
RUN python -m pip install --no-cache-dir --no-index --no-deps /tmp/current-wheel/*.whl \
    && groupadd --gid 10001 terminal-copy \
    && useradd --uid 10001 --gid 10001 --home-dir /var/lib/terminal-copy --no-create-home terminal-copy \
    && install -d -m 700 -o 10001 -g 10001 /var/lib/terminal-copy
COPY packaging/docker-client/desktop_bridge.py /opt/terminal-copy/desktop_bridge.py
ENV TERMINAL_COPY_CONFIG_DIR=/var/lib/terminal-copy
USER 10001:10001
CMD ["pushtext", "--help"]

FROM base AS app
WORKDIR /srv/terminal-copy
COPY server/requirements.txt server/requirements.txt
RUN python -m pip install --no-cache-dir -r server/requirements.txt
COPY server/ server/
COPY --from=release /src/site/ site/
USER 65532:65532
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--no-control-socket", "server.app:create_app()"]
