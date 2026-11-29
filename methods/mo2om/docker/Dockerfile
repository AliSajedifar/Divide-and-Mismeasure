FROM eclipse-temurin@sha256:ea0e59a081c886d919b177b7006ac02fbdc64e8ab7cae724e2afd62de42d6892 AS jdk
FROM python:3.11.13-slim-bookworm@sha256:86adf8dbadc3d6e82ee5dd2c74bec2e1c2467cdad47886280501df722372d2e1
COPY --from=jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk PATH=/opt/java/openjdk/bin:$PATH \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONUTF8=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 TOKENIZERS_PARALLELISM=false
WORKDIR /opt/methods
COPY mo2om/docker/requirements.txt mo2om/docker/requirements.txt
RUN python -m pip install --no-cache-dir -r mo2om/docker/requirements.txt && python -m pip check && python -m pip freeze --all > /opt/linux.lock.txt
RUN java -version && python -c "import torch,numpy,scipy,transformers; assert torch.__version__=='2.9.1+cpu' and not torch.cuda.is_available(); assert numpy.__version__=='1.26.4' and scipy.__version__=='1.16.3' and transformers.__version__=='4.44.2'"
COPY NOTICES.md NOTICES.md
COPY notices/Apache-2.0.txt notices/Apache-2.0.txt
COPY mo2om/notices mo2om/notices
COPY scripts/adapter_package.py scripts/adapter_package.py
COPY scripts/source_inventory.py scripts/source_inventory.py
COPY mo2om/config/implementation.json mo2om/config/implementation.json
COPY mo2om/scripts/verify_implementation.py mo2om/scripts/verify_implementation.py
COPY mo2om/config/model.json mo2om/config/model.json
COPY mo2om/scripts/run_java.py mo2om/scripts/run_java.py
COPY mo2om/docker/source-inventory.json mo2om/docker/source-inventory.json
RUN python -B scripts/source_inventory.py check mo2om
ENTRYPOINT ["python", "-B", "-u", "/opt/methods/mo2om/scripts/run_java.py"]
