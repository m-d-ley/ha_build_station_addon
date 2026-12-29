FROM alpine:3.20

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Werkzeuge für native Builds (git, node, C/C++), Docker-CLI für den Container-Builder
RUN apk add --no-cache \
        python3 \
        py3-pip \
        git \
        bash \
        docker-cli \
        nodejs \
        npm \
        make \
        gcc \
        g++ \
        musl-dev \
        python3-dev \
        libffi-dev \
        openssl-dev \
        ca-certificates \
        tzdata

# Flashen über esptool; schlägt die Installation fehl, bleibt das Add-on nutzbar
# (dann funktioniert nur ein eigenes Flash-Kommando).
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements.txt \
    || (echo "WARN: optionale Flash-Abhängigkeiten fehlen" \
        && pip3 install --no-cache-dir --break-system-packages pyserial || true)

WORKDIR /app
COPY app /app/app
COPY run.sh /run.sh
RUN chmod +x /run.sh && mkdir -p /data /share/build_station

EXPOSE 8099
CMD [ "/run.sh" ]
