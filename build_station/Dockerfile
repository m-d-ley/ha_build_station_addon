FROM alpine:3.20

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/opt/flashtools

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

# Flash-Werkzeuge (esptool, pyserial) in ein eigenes Verzeichnis installieren.
# Vorteile gegenüber einer System-Installation:
#  * kein PEP-668-Konflikt ("externally managed environment")
#  * unabhängig davon, wohin Alpine seine site-packages legt
#  * per ENV PYTHONPATH auch zur Laufzeit sichtbar
# cargo/rust wird nur während der Installation gebraucht (Architekturen ohne
# cryptography-Wheel, z. B. armv7) und danach wieder entfernt.
# Notausgang: --build-arg INSTALL_FLASH_TOOLS=0 überspringt den Schritt.
ARG INSTALL_FLASH_TOOLS=1
COPY requirements.txt /tmp/requirements.txt
RUN set -eux; \
    if [ "${INSTALL_FLASH_TOOLS}" = "0" ]; then echo "Flash-Werkzeuge uebersprungen"; exit 0; fi; \
    apk add --no-cache --virtual .flash-build-deps cargo rust; \
    mkdir -p /opt/flashtools; \
    pip3 install --no-cache-dir --no-warn-script-location --target /opt/flashtools -r /tmp/requirements.txt; \
    PYTHONPATH=/opt/flashtools python3 -c "import esptool, serial; print('Flash-Werkzeuge bereit:', esptool.__file__)"; \
    ls -la /opt/flashtools/bin || true; \
    apk del .flash-build-deps

WORKDIR /app
COPY app /app/app
COPY run.sh /run.sh
RUN chmod +x /run.sh && mkdir -p /data /share/build_station

EXPOSE 8099
CMD [ "/run.sh" ]
