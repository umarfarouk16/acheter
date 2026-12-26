FROM python:3.11-slim
RUN adduser --disabled-password --gecos "" appuser
WORKDIR /app
# Certificates used to check that the database really is our RDS instance
ADD --chmod=444 https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /etc/ssl/rds-global-bundle.pem
COPY --chown=appuser:appuser requirements.txt .
# The build tools in the base image have known weaknesses and are not needed to run
RUN pip install --no-cache-dir --require-hashes -r requirements.txt \
 && pip uninstall -y setuptools wheel
COPY --chown=appuser:appuser . .
ENV FLASK_ENV=production PYTHONUNBUFFERED=1
# SQLite files live here so a volume never hides the app code
RUN mkdir -p /data && chown appuser:appuser /data
ENV DATA_DIR=/data
USER appuser
# On AWS the rest of the file system is read-only. Declaring these here gives
# the Fargate volumes mounted on them the right owner.
VOLUME ["/data", "/tmp"]
EXPOSE 5111
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0) if urllib.request.urlopen('http://localhost:5111/health').status==200 else sys.exit(1)"
# --preload: initialise the database once, not once per worker
# --threads: browsers open spare connections, which would otherwise each block a worker
CMD ["gunicorn", "--preload", "--bind", "0.0.0.0:5111", "--workers", "3", "--threads", "8", "--timeout", "30", \
     "--access-logfile", "-", "--error-logfile", "-", "wsgi:app"]
