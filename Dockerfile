FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN pip install --no-cache-dir rubpy==7.3.5 aiortc==1.18.0 av==19.1.0
COPY . .
ENV DATA_DIR=/data
CMD ["python", "-u", "supervisor.py"]
