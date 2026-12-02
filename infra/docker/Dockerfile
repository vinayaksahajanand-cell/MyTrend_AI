# syntax=docker/dockerfile:1
# Mytrend_AI FaceFusion runtime image: SOFTWARE ONLY. No models, scripts, selfies, templates, outputs or keys inside.
# Base pinned by digest (amd64 manifest of nvidia/cuda:13.2.1-cudnn-runtime-ubuntu24.04, verified with `docker buildx imagetools inspect` on 2026-11-27;
# multi-arch index digest sha256:1c0c68dbf3258d32b446a02cb4be05c8478b65d320d7856ad33c4bbdf898ca86). CUDA 13.2 on other RunPod hosts is NOT verified.
ARG BASE=nvidia/cuda:13.2.1-cudnn-runtime-ubuntu24.04@sha256:53b6c818b38e88a6dcebb6da861fdd9ceb35e47735ba37b34ca09e68402b096b
FROM ${BASE}
ARG FF_COMMIT=decc6c9d8f8e014878624452c6e8fe208726b4ec
ENV DEBIAN_FRONTEND=noninteractive PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1 FF=/opt/facefusion VENV=/opt/ffenv LAB=/workspace/lab
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv git curl ca-certificates ffmpeg openssh-server util-linux coreutils procps \
 && rm -rf /var/lib/apt/lists/*
# FaceFusion 3.9.2 at the pinned commit (build fails if the commit differs)
RUN git clone --depth 1 --branch 3.9.2 https://github.com/facefusion/facefusion ${FF} \
 && test "$(git -C ${FF} rev-parse HEAD)" = "${FF_COMMIT}" \
 && mkdir -p ${FF}/.assets/models
# Python venv, same install command as scripts/pod_setup.sh
RUN python3 -m venv ${VENV} && ${VENV}/bin/pip install --upgrade pip \
 && cd ${FF} && PATH=${VENV}/bin:$PATH python install.py cuda@13 --skip-conda \
 && mkdir -p /opt/mytrend && ${VENV}/bin/pip freeze > /opt/mytrend/pip-freeze.txt \
 && ${VENV}/bin/python -c "import onnxruntime as o; print('onnxruntime', o.__version__, o.get_available_providers())"
COPY boot.sh fetch_models.sh selfcheck.sh /opt/mytrend/
RUN chmod +x /opt/mytrend/*.sh && mkdir -p /run/sshd /root/.ssh && chmod 700 /root/.ssh
RUN printf '%s\n' 'PasswordAuthentication no' 'KbdInteractiveAuthentication no' 'PermitRootLogin prohibit-password' > /etc/ssh/sshd_config.d/10-mytrend.conf
EXPOSE 22
ENTRYPOINT ["/opt/mytrend/boot.sh"]
