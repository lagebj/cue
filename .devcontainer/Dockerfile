# Node is for coding agents only. Debian's Python is the application runtime.
ARG NODE_VARIANT=24-trixie
FROM node:${NODE_VARIANT}
ARG OPENCODE_VERSION=1.18.8
ARG GITHUB_COPILOT_VERSION=latest
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
    sudo git ca-certificates curl jq ripgrep lsof procps iproute2 openssh-client \
    python3 python3-venv python3-pip python3-yaml python3-evdev \
    mpv ffmpeg alsa-utils evtest usbutils udisks2 udev \
    && rm -rf /var/lib/apt/lists/* \
    && printf 'node ALL=(root) NOPASSWD:ALL\n' > /etc/sudoers.d/node \
    && chmod 0440 /etc/sudoers.d/node
RUN npm install --global "opencode-ai@${OPENCODE_VERSION}" "@github/copilot@${GITHUB_COPILOT_VERSION}" \
    && npm cache clean --force
RUN mkdir -p /etc/claude-code /home/node/.claude \
    && chown node:node /home/node/.claude
COPY managed-settings.json /etc/claude-code/managed-settings.json
USER node
