FROM python:3.14-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY scraper.py uploader.py main.py ask.py ./
COPY docs/system-prompt.txt docs/
CMD ["python", "main.py"]
