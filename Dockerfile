# The website version: private space per visitor, no Python tool, no database connections.
FROM python:3.11-slim
WORKDIR /srv
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt
COPY run.py .
COPY app app
COPY static static
RUN useradd --system visitor && mkdir data && chown visitor data
USER visitor
ENV PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2 PORT=8000
CMD python run.py --public --no-browser --host 0.0.0.0 --port $PORT
