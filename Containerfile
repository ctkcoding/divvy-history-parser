FROM eclipse-temurin:21-jre AS photon-java

FROM python:3.13-slim

WORKDIR /app

COPY --from=photon-java /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk
ENV PATH="$JAVA_HOME/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /opt/photon \
    && curl -L --fail --retry 3 -o /opt/photon/photon.jar \
       https://github.com/komoot/photon/releases/download/1.3.0/photon-1.3.0.jar

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY parser ./parser
COPY app ./app

ENV PYTHONUNBUFFERED=1
ENV PHOTON_JAR=/opt/photon/photon.jar
ENV PHOTON_DATA_DIR=/photon_data
ENV PHOTON_HOST=127.0.0.1
ENV PHOTON_PORT=2322
EXPOSE 5000

CMD ["python", "-m", "flask", "--app", "app.server", "run", "--host", "0.0.0.0", "--port", "5000"]
