FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /data
RUN groupadd -g 10001 app && useradd -u 10001 -g app app && mkdir -p /data && chown -R 10001:10001 /data
USER 10001:10001
EXPOSE 8002
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8002"]

# Build Parte II - Circuit Breaker
