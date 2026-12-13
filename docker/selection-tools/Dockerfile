FROM python:3.14.4

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    cron openssh-client ca-certificates util-linux p7zip-full unzip && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

VOLUME /data

WORKDIR /app

RUN pip3 install --no-cache-dir --upgrade pip && pip3 install --no-cache-dir pipenv
COPY Pipfile Pipfile.lock ./

RUN pipenv install --system --deploy --ignore-pipfile

COPY . .

ENV PYTHONPATH=/app
ENV FILE_PATH_PAGEVIEWS=/data/pageviews
# For runs with the container's environment (docker exec). Cron strips it, so
# the monthly job passes --data-dir as well (see #1394).
ENV SELECTION_TOOLS_DATA_DIR=/data


RUN mkdir -p /etc/cron.monthly && \
    { \
      echo "#!/bin/sh"; \
      echo "cd /app"; \
      echo "export PYTHONPATH=/app"; \
      echo "/usr/bin/flock -w 0 /dev/shm/cron.lock python -m wp1.selection_tools.entrypoint build-all --data-dir /data"; \
    } > /etc/cron.monthly/wp1_selection_tools && \
    chmod a+x /etc/cron.monthly/wp1_selection_tools

CMD ["cron", "-f"]
