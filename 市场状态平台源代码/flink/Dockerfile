FROM python:3.12-slim AS deps
WORKDIR /deps
COPY infra/fetch.py flink/*.jar* ./
RUN python fetch.py kafka.jar ecj.jar

FROM flink:1.19.1-scala_2.12-java11 AS base
COPY --from=deps /deps/kafka.jar /opt/flink/lib/kafka.jar
FROM base AS compile
COPY --from=deps /deps/ecj.jar /tmp/ecj.jar
COPY flink/MarketJob.java /tmp/MarketJob.java
COPY flink/FlinkClusterBench.java /tmp/FlinkClusterBench.java
RUN java -jar /tmp/ecj.jar -11 -proc:none -cp "$(echo /opt/flink/lib/*.jar | tr ' ' ':')" -d /tmp/classes /tmp/MarketJob.java /tmp/FlinkClusterBench.java

FROM deps AS package
COPY --from=compile /tmp/classes /classes
RUN cd /classes && python -m zipfile -c /job.jar *.class

FROM base
COPY --from=package /job.jar /opt/flink/usrlib/job.jar
COPY flink/submit.sh /opt/flink/submit.sh
USER root
RUN sed -i 's/\r$//' /opt/flink/submit.sh && sh -n /opt/flink/submit.sh && mkdir /opt/flink/checkpoints && chown flink:flink /opt/flink/checkpoints
USER flink
