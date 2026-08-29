FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src src
RUN pip install --no-cache-dir . && useradd --system --no-create-home porchlight && mkdir /data
ENV PORCHLIGHT_DATABASE=/data/porchlight.db PYTHONUNBUFFERED=1
EXPOSE 8100
# A mounted disk belongs to root at first, so it is handed over before the server starts without root's rights.
CMD ["sh", "-c", "chown -R porchlight /data && exec setpriv --reuid=porchlight --regid=porchlight --clear-groups porchlight serve --host 0.0.0.0"]
