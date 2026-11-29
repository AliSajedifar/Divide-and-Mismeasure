FROM python@sha256:da047cb8f9d1d98e5c070f5300ba9f7274e33b8fc0e5be5ed88740aed1b95ba9
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
WORKDIR /opt/methods
COPY msextractor/docker/requirements.txt msextractor/docker/requirements.txt
RUN python -m pip install --no-cache-dir -r msextractor/docker/requirements.txt && python -m pip check && python -m pip freeze --all > /opt/linux.lock.txt
COPY NOTICES.md NOTICES.md
COPY msextractor/NOTICE.md msextractor/NOTICE.md
COPY msextractor/licenses msextractor/licenses
COPY msextractor/LICENSE msextractor/LICENSE
COPY scripts/adapter_package.py scripts/adapter_package.py
COPY scripts/source_inventory.py scripts/source_inventory.py
COPY msextractor/msextractor msextractor/msextractor
COPY msextractor/examples/small.json msextractor/examples/small.json
COPY msextractor/scripts/run_search.py msextractor/scripts/run_search.py
COPY msextractor/docker/source-inventory.json msextractor/docker/source-inventory.json
RUN python -B scripts/source_inventory.py check msextractor
ENTRYPOINT ["python", "-B", "-u", "/opt/methods/msextractor/scripts/run_search.py"]
