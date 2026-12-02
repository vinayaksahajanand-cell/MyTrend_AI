#!/usr/bin/env bash
# Container entrypoint (PID 1): SSH key, workspace layout, quick self-check, then run sshd in the background and stay PID 1 (keeps RunPod's environment)
# (RUNPOD_POD_ID is read from /proc/1/environ by our identity checks). Nothing secret is printed. No cloud credentials needed.
set -u
echo "== mytrend boot $(date -u +%FT%TZ)"
key="${SSH_PUBLIC_KEY:-${PUBLIC_KEY:-}}"
mkdir -p /root/.ssh /run/sshd /workspace/lab; chmod 700 /root/.ssh
if [ -n "$key" ]; then printf '%s\n' "$key" > /root/.ssh/authorized_keys; chmod 600 /root/.ssh/authorized_keys; echo "ssh: public key installed"
else echo "WARNING: PUBLIC_KEY is not set: nobody can log in over SSH"; fi
ssh-keygen -A >/dev/null 2>&1
[ -e /workspace/facefusion ] || ln -s /opt/facefusion /workspace/facefusion
[ -e /workspace/ffenv ] || ln -s /opt/ffenv /workspace/ffenv
bash /opt/mytrend/selfcheck.sh quick 2>&1 | tee /var/log/mytrend_boot_selfcheck.txt
echo "MYTREND_READY $(date -u +%FT%TZ) (models are fetched separately with /opt/mytrend/fetch_models.sh)"
# IMPORTANT: this script must STAY PID 1. If sshd were exec'd as PID 1 it would rewrite its own process memory (setproctitle) and
# wipe /proc/1/environ, which is where our identity checks read RUNPOD_POD_ID. So sshd runs in the background and a loop keeps it alive.
while true; do pgrep -x sshd >/dev/null || /usr/sbin/sshd -e; sleep 10; done
