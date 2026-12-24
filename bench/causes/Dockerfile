# One image per environment. Packages are installed here; the pipelines run later without network.
ARG PYTHON=3.12
FROM python:${PYTHON}-slim
ARG APT=""
ARG PIP=""
RUN if [ -n "$APT" ]; then apt-get update && apt-get install -y --no-install-recommends $APT && rm -rf /var/lib/apt/lists/*; fi
ENV PIP_ROOT_USER_ACTION=ignore
RUN pip install --no-cache-dir $PIP
RUN useradd --create-home runner
USER runner
WORKDIR /work
