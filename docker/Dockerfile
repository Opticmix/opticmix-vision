ARG UBUNTU=24.04
FROM ubuntu:${UBUNTU}

ARG OPTICMIX_VISION_VERSION=0.0.12

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 python3-venv libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/opticmix \
 && /opt/opticmix/bin/pip install --no-cache-dir --disable-pip-version-check "opticmix-vision==${OPTICMIX_VISION_VERSION}"

ENV PATH=/opt/opticmix/bin:$PATH \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --groups video weevia
USER weevia
WORKDIR /home/weevia

CMD ["python", "-m", "opticmix_vision.doctor"]
