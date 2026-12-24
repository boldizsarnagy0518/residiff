# One image per environment. Packages are installed here; the pipelines run later without network.
ARG PYTHON=3.12
FROM python:${PYTHON}-slim
ARG APT=""
ARG PIP=""
RUN if [ -n "$APT" ]; then apt-get update && apt-get install -y --no-install-recommends $APT && rm -rf /var/lib/apt/lists/*; fi
RUN pip install --no-cache-dir --root-user-action=ignore $PIP
RUN useradd --create-home runner
USER runner
WORKDIR /work
