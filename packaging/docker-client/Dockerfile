FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    TERMINAL_COPY_CONFIG_DIR=/var/lib/terminal-copy
COPY *.whl /tmp/terminal-copy-wheel/
RUN python -m pip install --no-cache-dir --no-deps --no-index /tmp/terminal-copy-wheel/*.whl \
    && rm -r /tmp/terminal-copy-wheel \
    && install -d -m 700 -o 10001 -g 10001 /var/lib/terminal-copy
COPY desktop_bridge.py /opt/terminal-copy/desktop_bridge.py
USER 10001:10001
CMD ["pushtext", "--help"]
