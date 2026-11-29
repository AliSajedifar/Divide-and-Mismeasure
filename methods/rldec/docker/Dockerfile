FROM python:3.11.13-slim-bookworm@sha256:86adf8dbadc3d6e82ee5dd2c74bec2e1c2467cdad47886280501df722372d2e1
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 RAY_USAGE_STATS_ENABLED=0
WORKDIR /opt/methods
COPY rldec/docker/requirements.txt rldec/docker/requirements.txt
RUN python -m pip install --no-cache-dir torch==2.2.2+cpu --index-url https://download.pytorch.org/whl/cpu
RUN python -m pip install --no-cache-dir -r rldec/docker/requirements.txt && python -m pip check && python -m pip freeze --all > /opt/linux.lock.txt
COPY NOTICES.md NOTICES.md
COPY rldec/NOTICE.md rldec/NOTICE.md
COPY rldec/LICENSE rldec/LICENSE
COPY scripts/adapter_package.py scripts/adapter_package.py
COPY scripts/source_inventory.py scripts/source_inventory.py
COPY rldec/rldec rldec/rldec
COPY rldec/examples/small-cpu.json rldec/examples/small-cpu.json
COPY rldec/config/cpu.json rldec/config/cpu.json
COPY rldec/scripts/run_cpu.py rldec/scripts/run_cpu.py
COPY rldec/docker/source-inventory.json rldec/docker/source-inventory.json
RUN python -B scripts/source_inventory.py check rldec
ENTRYPOINT ["python", "-B", "-u", "/opt/methods/rldec/scripts/run_cpu.py"]
