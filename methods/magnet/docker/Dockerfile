FROM python:3.11-slim@sha256:da047cb8f9d1d98e5c070f5300ba9f7274e33b8fc0e5be5ed88740aed1b95ba9
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 CUDA_VISIBLE_DEVICES=-1 MPLBACKEND=Agg NLTK_DATA=/opt/methods/magnet/resources/nltk_data
WORKDIR /opt/methods
COPY magnet/docker/requirements.txt magnet/docker/requirements.txt
RUN python -m pip install --no-cache-dir -r magnet/docker/requirements.txt && python -m pip check && python -m pip freeze --all > /opt/linux.lock.txt
COPY NOTICES.md NOTICES.md
COPY magnet/CC-BY-4.0.txt magnet/CC-BY-4.0.txt
COPY notices/Apache-2.0.txt notices/Apache-2.0.txt
COPY scripts/adapter_package.py scripts/adapter_package.py
COPY scripts/source_inventory.py scripts/source_inventory.py
COPY magnet/graph_embedding magnet/graph_embedding
COPY magnet/examples/small.json magnet/examples/small.json
COPY magnet/scripts/run_frdg.py magnet/scripts/run_frdg.py
COPY magnet/docker/source-inventory.json magnet/docker/source-inventory.json
RUN python -B scripts/source_inventory.py check magnet
ENTRYPOINT ["python", "-B", "-u", "/opt/methods/magnet/scripts/run_frdg.py"]
