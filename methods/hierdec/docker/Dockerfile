FROM python@sha256:da047cb8f9d1d98e5c070f5300ba9f7274e33b8fc0e5be5ed88740aed1b95ba9
ENV PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1 TZ=UTC
WORKDIR /opt/methods
COPY hierdec/docker/requirements.txt hierdec/docker/requirements.txt
RUN python -m pip install --no-cache-dir -r hierdec/docker/requirements.txt && python -m pip check && python -m pip freeze --all > /opt/linux.lock.txt
COPY NOTICES.md NOTICES.md
COPY hierdec/NOTICE.md hierdec/NOTICE.md
COPY notices/Apache-2.0.txt notices/Apache-2.0.txt
COPY scripts/adapter_package.py scripts/adapter_package.py
COPY scripts/source_inventory.py scripts/source_inventory.py
COPY hierdec/hydec hierdec/hydec
COPY hierdec/scripts/run_static.py hierdec/scripts/run_static.py
COPY hierdec/docker/source-inventory.json hierdec/docker/source-inventory.json
RUN python -B scripts/source_inventory.py check hierdec
ENTRYPOINT ["python", "-B", "-u", "/opt/methods/hierdec/scripts/run_static.py"]
