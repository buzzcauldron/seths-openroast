# Runs Openroast on a virtual display and serves it to a browser via noVNC.
FROM python:3.12-slim-trixie

RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc openbox novnc websockify tini \
        libgl1 libegl1 libglib2.0-0 libfontconfig1 libdbus-1-3 \
        libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
        libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
        libxcb-xinerama0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --groups dialout roaster

WORKDIR /app
COPY docker/requirements.txt docker/requirements.txt
RUN pip install --no-cache-dir -r docker/requirements.txt

COPY openroast openroast
COPY docker/entrypoint.sh /usr/local/bin/openroast-entrypoint
RUN chmod 755 /usr/local/bin/openroast-entrypoint

# Fill the browser view with the main window; dialogs keep their own size.
RUN sed -i 's#</applications>#<application type="normal" title="*Openroast v*"><maximized>yes</maximized></application></applications>#' \
    /etc/xdg/openbox/rc.xml

USER roaster
ENV DISPLAY=:0 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 6080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD \
    python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:6080/vnc.html', timeout=4)"
ENTRYPOINT ["tini", "-g", "--", "openroast-entrypoint"]
