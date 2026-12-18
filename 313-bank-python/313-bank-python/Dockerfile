FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt


COPY bank313/ ./bank313/
COPY wsgi.py . 

RUN useradd  -m --system -s /usr/sbin/nologin bankuser
USER bankuser

EXPOSE 8000
ENV PYTHONUNBUFFERED=1

CMD ["gunicorn", "--bind","0.0.0.0:8000", "wsgi:app"]