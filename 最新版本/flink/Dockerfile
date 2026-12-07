FROM flink:1.19.1-scala_2.12-java11

# Install Python 3 + PyFlink 1.19.1 and Kafka SQL Connector JAR for real Flink streaming jobs
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-pip python3-dev build-essential curl \
    && ln -sf /usr/bin/python3 /usr/bin/python \
    && pip3 install --no-cache-dir apache-flink==1.19.1 \
    && curl -fsSL -o /opt/flink/lib/flink-sql-connector-kafka-3.2.0-1.19.jar \
        https://repo1.maven.org/maven2/org/apache/flink/flink-sql-connector-kafka/3.2.0-1.19/flink-sql-connector-kafka-3.2.0-1.19.jar \
    && apt-get purge -y build-essential python3-dev \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

USER flink
WORKDIR /opt/flink
