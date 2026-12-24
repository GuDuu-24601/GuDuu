# The operator pins a current Playwright release by digest at publication, with the same
# package version: an old browser must not open untrusted pages. No application data here.
ARG PLAYWRIGHT_IMAGE
FROM ${PLAYWRIGHT_IMAGE}
ARG PLAYWRIGHT_VERSION
RUN pip install --no-cache-dir "playwright==${PLAYWRIGHT_VERSION:?set PLAYWRIGHT_VERSION}"
COPY wire.py render.py session.py step.py proxy.py /app/
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
ENTRYPOINT ["python3", "/app/render.py"]
