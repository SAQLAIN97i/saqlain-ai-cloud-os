# Keep the maintained Python 3.12 toolchain, but remove the stale Yarn
# apt source shipped by the upstream image before Docker-in-Docker runs apt.
FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm

USER root
RUN set -eu; \
    for source in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do \
      [ -f "$source" ] || continue; \
      if grep -q "dl.yarnpkg.com" "$source"; then \
        echo "Removing stale Yarn apt source: $source"; \
        rm -f "$source"; \
      fi; \
    done
USER vscode
