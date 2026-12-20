FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7
COPY --chmod=0555 worker.py /opt/agentguard/worker.py
USER 65534:65534
WORKDIR /src
ENTRYPOINT ["python", "-I", "-B", "-u", "/opt/agentguard/worker.py"]
