FROM python:3.13-slim

RUN useradd --create-home --uid 1000 app
WORKDIR /home/app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
USER app

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:7860/liveness', timeout=4)"

CMD ["panel", "serve", "app.py", "--address", "0.0.0.0", "--port", "7860", "--num-procs", "2", "--warm", "--liveness", "--index", "app"]
