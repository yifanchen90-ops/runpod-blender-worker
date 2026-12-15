FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive

# Blender headless 仍需要一批 X/GL 运行库（不装会在启动时报错）
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-pip curl xz-utils ca-certificates \
      libxi6 libxxf86vm1 libxfixes3 libxrender1 libgl1 libxkbcommon0 libsm6 libice6 \
 && rm -rf /var/lib/apt/lists/*

# 官方 tarball 安装 Blender（无官方 Docker 镜像）
ARG BLENDER_VERSION=4.2.3
ARG BLENDER_SERIES=4.2
RUN curl -fsSL -o /tmp/blender.tar.xz \
      "https://download.blender.org/release/Blender${BLENDER_SERIES}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" \
 && mkdir -p /opt/blender \
 && tar -xJf /tmp/blender.tar.xz -C /opt/blender --strip-components=1 \
 && rm /tmp/blender.tar.xz \
 && ln -s /opt/blender/blender /usr/local/bin/blender

RUN pip3 install --no-cache-dir runpod boto3

WORKDIR /app
COPY handler.py /app/handler.py
COPY driver.py /app/driver.py

CMD ["python3", "-u", "/app/handler.py"]
