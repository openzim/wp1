FROM python:3.14.4

# Meta
LABEL maintainer="kiwix"

# For the selection-tools service (docker/selection-tools): zipping the lists
# and uploading them.
RUN apt-get update && \
    apt-get install -y --no-install-recommends openssh-client p7zip-full unzip && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Python app
WORKDIR /usr/src
COPY . app

RUN pip3 install --no-cache-dir --upgrade pip && pip3 install --no-cache-dir pipenv
WORKDIR /usr/src/app
RUN pipenv install --system --deploy --ignore-pipfile

# Recurring jobs (formerly system cron) are scheduled by the `rq cron`
# supervisord program; see cron_config.py.

# Start
CMD supervisord -c /usr/src/app/supervisord.conf -n
