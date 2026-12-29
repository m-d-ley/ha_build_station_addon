FROM alpine:3.20

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/opt/flashtools:/opt/pio \
    PLATFORMIO_CORE_DIR=/data/platformio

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

# Flash-Werkzeuge (esptool, pyserial) landen in /opt/flashtools und werden per
# PYTHONPATH eingebunden (kein PEP-668-Problem, unabhängig von site-packages).
#
# Wichtig: Dieser Schritt ist NICHT build-kritisch. Schlägt die Installation
# fehl (kein Netz, Architektur ohne Wheel, kein Compiler), entsteht trotzdem ein
# lauffähiges Image – esptool lässt sich dann in der Oberfläche nachinstallieren
# (Knopf in der Fußzeile, Ziel /data/pylibs, bleibt bei Updates erhalten).
#
# Erst Wheels versuchen (schnell, kein Compiler), dann Quelltext, dann Warnung.
# Notausgang: --build-arg INSTALL_FLASH_TOOLS=0
ARG INSTALL_FLASH_TOOLS=1
COPY requirements.txt /tmp/requirements.txt
RUN set -eux; \
    if [ "${INSTALL_FLASH_TOOLS}" = "0" ]; then \
        echo "==> Flash-Werkzeuge uebersprungen (INSTALL_FLASH_TOOLS=0)"; \
        exit 0; \
    fi; \
    mkdir -p /opt/flashtools; \
    echo "==> 1/3 nur Wheels installieren"; \
    if pip3 install --no-cache-dir --no-warn-script-location --only-binary=:all: \
            --target /opt/flashtools -r /tmp/requirements.txt \
            > /tmp/pip-wheels.log 2>&1; then \
        tail -n 3 /tmp/pip-wheels.log || true; \
        echo "==> Flash-Werkzeuge installiert (Wheels)"; \
    else \
        echo "==> Wheels nicht nutzbar, pip sagt:"; \
        tail -n 25 /tmp/pip-wheels.log || true; \
        echo "==> 2/3 Installation aus Quelltext"; \
        if pip3 install --no-cache-dir --no-warn-script-location \
                --target /opt/flashtools -r /tmp/requirements.txt \
                > /tmp/pip-source.log 2>&1; then \
            tail -n 3 /tmp/pip-source.log || true; \
            echo "==> Flash-Werkzeuge installiert (Quelltext)"; \
        else \
            echo "==> Quelltext-Installation fehlgeschlagen, pip sagt:"; \
            tail -n 25 /tmp/pip-source.log || true; \
            echo "==> WARNUNG: Flash-Werkzeuge nicht installiert"; \
            echo "==> Nachinstallation ueber die Oberflaeche (Ziel /data/pylibs)"; \
            echo "==> oder eigenes Flash-Kommando im Job hinterlegen"; \
        fi; \
    fi; \
    echo "==> PlatformIO installieren"; \
    mkdir -p /opt/pio /usr/local/bin; \
    if pip3 install --no-cache-dir --no-warn-script-location --only-binary=:all: \
            --target /opt/pio platformio \
            > /tmp/pip-pio.log 2>&1; then \
        tail -n 3 /tmp/pip-pio.log || true; \
        echo "==> PlatformIO installiert (Wheels)"; \
    elif pip3 install --no-cache-dir --no-warn-script-location \
            --target /opt/pio platformio \
            > /tmp/pip-pio.log 2>&1; then \
        echo "==> PlatformIO installiert (Quelltext)"; \
    else \
        echo "==> PlatformIO nicht nutzbar, pip sagt:"; \
        tail -n 25 /tmp/pip-pio.log || true; \
        echo "==> WARNUNG: PlatformIO nicht installiert (Nachinstallation moeglich)"; \
    fi; \
    if [ -x /opt/pio/bin/pio ]; then \
        ln -sf /opt/pio/bin/pio /usr/local/bin/pio; \
        echo "==> pio verfuegbar"; \
    fi; \
    echo "==> 3/3 Pruefung"; \
    PYTHONPATH=/opt/flashtools python3 -c "import esptool; print('==> esptool importierbar')" \
        || echo "==> esptool NICHT importierbar (Nachinstallation moeglich)"; \
    ls -la /opt/flashtools/bin || true; \
    (command -v pio >/dev/null 2>&1 && echo "==> pio: $(command -v pio)") \
        || echo "==> pio NICHT gefunden (Nachinstallation ueber die Oberflaeche)"

WORKDIR /app
COPY app /app/app
COPY run.sh /run.sh
RUN chmod +x /run.sh && mkdir -p /data /share/build_station

EXPOSE 8099
CMD [ "/run.sh" ]
