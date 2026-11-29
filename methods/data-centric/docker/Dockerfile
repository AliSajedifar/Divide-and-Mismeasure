FROM eclipse-temurin@sha256:ea0e59a081c886d919b177b7006ac02fbdc64e8ab7cae724e2afd62de42d6892 AS jdk
FROM python@sha256:da047cb8f9d1d98e5c070f5300ba9f7274e33b8fc0e5be5ed88740aed1b95ba9
COPY --from=jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk PATH=/opt/java/openjdk/bin:$PATH
WORKDIR /opt/methods
COPY data-centric/docker/requirements.txt data-centric/docker/requirements.txt
RUN python -m pip install --no-cache-dir --no-deps torch==2.9.1+cpu --index-url https://download.pytorch.org/whl/cpu
RUN python -m pip install --no-cache-dir -r data-centric/docker/requirements.txt && python -m pip check && python -m pip freeze --all > /opt/linux.lock.txt
COPY NOTICES.md NOTICES.md
COPY notices/Apache-2.0.txt notices/Apache-2.0.txt
COPY scripts/adapter_package.py scripts/adapter_package.py
COPY scripts/source_inventory.py scripts/source_inventory.py
COPY data-centric/config data-centric/config
COPY data-centric/scripts/external_implementation.py data-centric/scripts/external_implementation.py
COPY data-centric/scripts/run_java.py data-centric/scripts/run_java.py
COPY data-centric/docker/source-inventory.json data-centric/docker/source-inventory.json
RUN python -B scripts/source_inventory.py check data-centric
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 CUDA_VISIBLE_DEVICES="" MPLBACKEND=Agg
ENTRYPOINT ["python", "-B", "-u", "/opt/methods/data-centric/scripts/run_java.py"]
