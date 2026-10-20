# CPython 3.12.14, Debian bookworm, linux/amd64 manifest (not a mutable tag).
FROM python:3.12.14-slim-bookworm@sha256:1aaa65a85fda306ffb8b910824d4e93bdce61e212c7e87168123ea3073b41a1a
ENV PYTHONUTF8=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
    PYTHONPATH=/opt/jvm-optimizer/engine:/opt/jvm-optimizer/load
WORKDIR /opt/jvm-optimizer
COPY infra/optimizer/requirements-linux-amd64.txt ./requirements.txt
COPY infra/optimizer/build-provenance.json ./build-provenance.json
RUN --mount=type=bind,source=.tools/optimizer-wheels,target=/wheels,readonly --network=none \
    python -c "import hashlib,json,pathlib; p=pathlib.Path; assert hashlib.sha256(p('requirements.txt').read_bytes()).hexdigest()==json.loads(p('build-provenance.json').read_bytes())['requirements_sha256']" \
    && python -m pip install --no-cache-dir --disable-pip-version-check \
    --no-index --find-links=/wheels --only-binary=:all: --require-hashes -r requirements.txt \
    && python -m pip check \
    && install -d -m 0750 -o 10001 -g 10001 /data
COPY src/optimizer-engine/jvm_optimizer ./engine/jvm_optimizer
COPY src/load-generator/jvm_load ./load/jvm_load
COPY infra/optimizer/example.json ./example.json
USER 10001:10001
STOPSIGNAL SIGTERM
ENTRYPOINT ["python", "-m", "jvm_optimizer.cli"]
CMD ["check", "/opt/jvm-optimizer/example.json"]
